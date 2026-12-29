import pytest

from linkgraph import urls
from linkgraph.config import Config
from linkgraph.model import Document, Fetched, FoundLink
from linkgraph.store import Store, Target
from linkgraph.suggest import assess, score


@pytest.fixture
def store(tmp_path):
    opened = Store.open(tmp_path)
    yield opened
    opened.close()


LONG = " ".join(["plain"] * 200)
NEXT = "https://e.com/docs/next"


def read(store, url, text=LONG, links=(NEXT,), title="Page", complete=True):
    source = store.ensure_source("web", urls.origin_of(url))
    node = store.ensure_node(url, source, "page", url, origin="user", status="approved")
    targets = [Target(x, urls.source_id("web", urls.origin_of(x)), "web", urls.origin_of(x),
                      "page", x, FoundLink(x, "Webhook guide")) for x in links]
    store.save_page(node.node_id, Fetched(url, url),
                    Document(title=title, markdown=text, body_without_links=text),
                    targets, complete=complete)


def run(store):
    return assess.assess(store, Config())


def rule(**changes):
    given = {"has_goal": True, "best": .8, "coverage": 1.0, "pages": 8, "gain": .05,
             "thresholds": Config().thresholds} | changes
    return assess.decide(**given)


@pytest.mark.parametrize("changes,expected", [
    ({"best": None}, ("enough", "no_links_left")),
    ({"best": .39}, ("enough", "only_weak_links")),
    ({}, ("enough", "goal_covered")),
    ({"has_goal": False, "coverage": None}, ("enough", "little_new")),
    ({"coverage": .5}, ("suggest", "goal_gaps")),
    ({"gain": .5}, ("suggest", "new_material")),
    ({"gain": None}, ("suggest", "new_material")),
    ({"pages": 4}, ("suggest", "new_material")),
    ({"has_goal": False, "coverage": None, "pages": 7}, ("suggest", "new_material")),
])
def test_each_verdict_rule(changes, expected):
    assert rule(**changes) == expected


def test_one_page_with_every_goal_term_is_not_covered_enough(store):
    store.set_goal("webhook retries")
    read(store, "https://e.com/docs/a", title="Webhook retries")
    result = run(store)
    assert result["coverage"] == 1.0 and result["reason_code"] != "goal_covered"


def test_thin_pages_do_not_count_as_knowledge(store):
    for i in range(10):
        read(store, f"https://e.com/docs/p{i}", text="short")
    result = run(store)
    assert result["reason_code"] != "little_new"
    assert store.substantive_pages(150) == []


def test_repeated_pages_give_little_new(store):
    for i in range(9):      # one link each: a link on every page counts as a menu
        read(store, f"https://e.com/docs/p{i}", links=(f"https://e.com/docs/q{i}",))
    result = run(store)
    assert result["reason_code"] == "little_new"
    assert result["candidates"], "top links are shown even for 'enough'"


def test_incomplete_pages_do_not_count(store):
    read(store, "https://e.com/docs/a", complete=False)
    assert store.substantive_pages(150) == []


def test_result_reports_gaps_and_stores_suggestions(store):
    store.set_goal("webhook retries")
    read(store, "https://e.com/docs/a")
    result = run(store)
    assert result["missing"] == ["webhook", "retries"]
    assert result["verdict"] == "suggest" and result["reason_code"] == "goal_gaps"
    first = result["candidates"][0]
    assert 'Mentions "webhook"' in first["reasons"][0]
    rows = store.suggestions(result["assessment_id"])
    assert [r["suggestion_id"] for r in rows] == [c["suggestion_id"] for c in result["candidates"]]
    assert rows[0]["decision"] == "pending"
    assert result["notes_to_read"] == []


def test_notes_to_read_use_the_goal(store):
    store.set_goal("plain")
    read(store, "https://e.com/docs/a")
    assert [n["title"] for n in run(store)["notes_to_read"]] == ["Page"]


def test_secrets_are_not_shown(store):
    read(store, "https://e.com/docs/a", links=("https://e.com/x?token=abc123",))
    assert "abc123" not in str(run(store))


def candidate(**changes):
    given = {"node_id": "n", "key": "k", "url": "https://new.org/a.pdf", "host": "new.org",
             "depth": 1, "score": .5, "parts": {}, "penalty": 0, "sources": 4,
             "locality": "external", "matched": ("limit", "rate"), "robots_checked": True}
    return score.Candidate(**(given | changes))


def test_reasons_are_templates_and_at_most_three():
    gaps = {"rate": "rate", "limit": "limits"}
    assert assess.reasons(candidate(), gaps, set()) == [
        'Mentions "rate limits", which your notes do not cover yet',
        "Linked from 4 pages you have read", "New site: new.org"]
    assert assess.reasons(candidate(robots_checked=False), gaps, set())[-1] \
        == "Robots rules not checked yet"
    assert assess.reasons(candidate(matched=(), sources=1), {}, {"new.org"}) == ["PDF"]
    assert assess.reasons(candidate(url="https://github.com/o/r", host="github.com", matched=(),
                                    sources=1, locality="same_section"), {}, set()) == [
        "Same section of github.com", "Code repository"]


def test_goal_words_keep_the_users_spelling():
    assert assess.goal_words("Retries and Rate Limits.") == {
        "retrie": "retries", "rate": "rate", "limit": "limits"}
