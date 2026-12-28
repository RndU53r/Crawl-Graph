import json
import socket
from collections import Counter
from pathlib import Path

import pytest

from linkgraph import urls
from linkgraph.model import Document, Fetched, FoundLink
from linkgraph.store import Store, Target
from linkgraph.suggest import score

VECTORS = json.loads((Path(__file__).parents[2]
                      / "docs/plan/contracts/scoring_vectors.json").read_text())


@pytest.mark.parametrize("vector", VECTORS["vectors"], ids=lambda v: v["name"])
def test_contract_vectors(vector):
    parts, penalty, total = score.score_link(**vector["input"])
    assert parts == vector["parts"]
    assert penalty == pytest.approx(vector["penalty"])
    assert total == vector["score"]


def test_constants_match_contract():
    assert score.WEIGHTS == VECTORS["weights"]
    assert score.POSITION == VECTORS["position"]
    assert score.LOCALITY == VECTORS["locality"]


@pytest.fixture
def store(tmp_path):
    opened = Store.open(tmp_path)
    yield opened
    opened.close()


def read(store, url, links=(), text="hello", origin="user"):
    """Save ``url`` as a read page. ``links`` are FoundLinks or plain addresses."""
    source = store.ensure_source("web", urls.origin_of(url))
    node = store.ensure_node(url, source, "page", url, origin=origin, status="approved")
    targets = []
    for link in links:
        link = FoundLink(link) if isinstance(link, str) else link
        at = urls.origin_of(link.url)
        targets.append(Target(link.url, urls.source_id("web", at), "web", at, "page",
                              link.url, link))
    store.save_page(node.node_id, Fetched(url, url),
                    Document(title="T", markdown=text, body_without_links=text),
                    targets, complete=True)


def ranked(store):
    return {c.url: c for c in score.rank(store).candidates}


HOME = "https://docs.example.com/api/index"


@pytest.mark.parametrize("url,reason", [
    ("https://e.com/a.png", "unsupported_type"),
    ("https://e.com/app.JS", "unsupported_type"),
    ("https://e.com/log-out", "action_link"),
    ("https://e.com/logout.php", "action_link"),
    ("https://e.com/p?add-to-cart=3", "action_link"),
    ("https://e.com/1/2/3/4/5/6/7/8/9", "trap_pattern"),
    ("https://e.com/a/x/a/y/a", "trap_pattern"),
    ("https://e.com/s?a=1&b=2&c=3&d=4&e=5", "trap_pattern"),
    ("http://127.0.0.1/x", "private_address"),
    ("http://[::1]/x", "private_address"),
    ("http://localhost:8000/x", "private_address"),
    ("https://api.e.com/releases%7B/id%7D", "trap_pattern"),
    ("https://e.com/shared/guide", None),
    ("https://e.com/2024/05/post", None),
])
def test_exclusion(url, reason):
    assert score.exclusion(url, Counter()) == reason


def test_calendar_becomes_a_trap_only_when_large():
    url = "https://e.com/2024/05/post"
    assert score.exclusion(url, Counter({"e.com": 20})) is None
    assert score.exclusion(url, Counter({"e.com": 21})) == "trap_pattern"


def test_excluded_links_are_counted(store):
    read(store, HOME, ["https://e.com/a.png", "https://e.com/logout", "https://e.com/ok"])
    result = score.rank(store)
    assert [c.url for c in result.candidates] == ["https://e.com/ok"]
    assert result.excluded == {"action_link": 1, "unsupported_type": 1}


def test_cached_robots_rules_are_used_and_unknown_ones_noted(store):
    read(store, HOME, ["https://a.com/no", "https://a.com/yes", "https://b.com/x",
                       "https://c.com/x"])
    store.save_host("https://a.com", "ok", "User-agent: *\nDisallow: /no", store.now())
    store.save_host("https://c.com", "none", None, store.now())
    result = score.rank(store)
    assert result.excluded == {"robots_blocked": 1}
    checked = {c.url: c.robots_checked for c in result.candidates}
    assert checked == {"https://a.com/yes": True, "https://b.com/x": False,
                       "https://c.com/x": True}


def test_read_and_dismissed_pages_are_not_suggested(store):
    read(store, HOME, ["https://e.com/a", "https://e.com/b"])
    read(store, "https://e.com/a")
    store.set_status(urls.node_id("https://e.com/b"), "dismissed")
    assert ranked(store) == {}


def test_goal_terms_in_the_address_or_around_the_link(store):
    store.set_goal("rate limits")
    read(store, HOME, ["https://docs.example.com/api/rate-limits",
                       FoundLink("https://docs.example.com/api/x", "quota", "Rate limits"),
                       "https://docs.example.com/api/other"])
    found = ranked(store)
    assert found["https://docs.example.com/api/rate-limits"].parts["relevance"] == 1.0
    assert found["https://docs.example.com/api/x"].matched == ("limit", "rate")
    assert found["https://docs.example.com/api/other"].parts["relevance"] == 0.0


def test_without_a_goal_the_users_pages_supply_the_terms(store):
    read(store, HOME, ["https://e.com/webhooks"], text="webhooks webhooks delivery")
    assert ranked(store)["https://e.com/webhooks"].matched == ("webhook",)


def test_locality(store):
    read(store, HOME, ["https://docs.example.com/api/a", "https://docs.example.com/blog/a",
                       "https://example.com/a", "https://other.org/a"])
    assert {c.url: c.locality for c in score.rank(store).candidates} == {
        "https://docs.example.com/api/a": "same_section",
        "https://docs.example.com/blog/a": "same_host",
        "https://example.com/a": "related_host",
        "https://other.org/a": "external"}


def test_support_ignores_menus_and_menu_links_on_every_page_are_penalised(store):
    menu = FoundLink("https://e.com/about", "About", position="nav")
    for i in range(5):
        shared = FoundLink("https://e.com/shared", "Shared guide")
        read(store, f"https://e.com/p{i}", [menu, shared] if i < 2 else [menu])
    found = ranked(store)
    assert found["https://e.com/about"].sources == 0
    assert found["https://e.com/about"].penalty == pytest.approx(.3)
    assert found["https://e.com/shared"].sources == 2
    assert found["https://e.com/shared"].penalty == 0


def test_generic_anchor_penalty_needs_every_anchor_to_be_generic(store):
    read(store, HOME, [FoundLink("https://e.com/a", " Click  Here "),
                       FoundLink("https://e.com/b", "Pricing")])
    found = ranked(store)
    assert found["https://e.com/a"].penalty == pytest.approx(.1)
    assert found["https://e.com/b"].penalty == 0


def test_order_is_stable_and_ties_break_by_key(store):
    read(store, HOME, ["https://o.com/c", "https://o.com/a", "https://o.com/b"])
    first = [c.key for c in score.rank(store).candidates]
    assert first == [c.key for c in score.rank(store).candidates]
    scores = {c.score for c in score.rank(store).candidates}
    assert len(scores) == 1 and first == sorted(first)


def test_scoring_makes_no_network_request(store, monkeypatch):
    read(store, HOME, ["https://unknown.example.org/a"])

    def refuse(*args, **kwargs):
        raise AssertionError("network used")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    monkeypatch.setattr(socket, "socket", refuse)
    assert len(score.rank(store).candidates) == 1


def test_weights_can_be_changed(store):
    read(store, HOME, ["https://e.com/a"])
    zero = dict.fromkeys(score.WEIGHTS, 0)
    assert score.rank(store, zero).candidates[0].score == 0


def candidates(*hosts):
    return [score.Candidate(str(i), str(i), "", host, 1, 0.5, {}, 0, 0, "external", (), True)
            for i, host in enumerate(hosts)]


@pytest.mark.parametrize("hosts,expected", [
    (["a"] * 30, {"a": 20}),
    (["a"] * 30 + ["b"] * 30, {"a": 10, "b": 10}),
    (["a"] * 30 + ["b"], {"a": 19, "b": 1}),
    (["a"] * 30 + ["b"] * 30 + ["c"] * 30, {"a": 8, "b": 8, "c": 4}),
    (["a"] * 3, {"a": 3}),
])
def test_shortlist_leaves_room_for_other_hosts(hosts, expected):
    assert Counter(c.host for c in score.shortlist(candidates(*hosts))) == expected
