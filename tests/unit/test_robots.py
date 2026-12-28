import threading
from datetime import UTC, datetime, timedelta

import pytest

from linkgraph.errors import LinkGraphError
from linkgraph.model import Limits
from linkgraph.net.client import Client
from linkgraph.net.robots import HostPacer, Robots


def rules(site, guard, **kwargs):
    return Robots(Client(Limits(tries=1), guard), **kwargs)


def test_404_allows(site, guard):
    assert rules(site, guard).check(site.url + "/a") == 1.0


def test_500_blocks_as_unreachable(site, guard):
    site.add("/robots.txt", "", status=500)
    with pytest.raises(LinkGraphError) as caught:
        rules(site, guard).check(site.url + "/a")
    assert caught.value.code == "robots_unreachable"


def test_stale_copy_is_used_while_the_site_is_down(site, guard):
    site.add("/robots.txt", "", status=500)
    old = (datetime.now(UTC) - timedelta(days=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cached = {site.url: {"robots_state": "none", "robots_body": None, "robots_fetched_at": old}}
    assert rules(site, guard, cached=cached).check(site.url + "/a") == 1.0


def test_longest_rule_wins_and_delay_is_capped(site, guard):
    site.add("/robots.txt", "User-agent: *\nDisallow: /a\nAllow: /a/b\nCrawl-delay: 900\n",
             content_type="text/plain")
    checker = rules(site, guard)
    assert checker.check(site.url + "/a/b/c") == 30
    with pytest.raises(LinkGraphError) as caught:
        checker.check(site.url + "/a/x")
    assert caught.value.code == "robots_blocked"
    assert [p for p, _ in site.requests] == ["/robots.txt"]   # cached


def test_one_request_per_host_at_a_time():
    pacer, active, seen = HostPacer(sleep=lambda _s: None), [], []

    def work():
        with pacer.turn("https://e.com"):
            active.append(1)
            seen.append(len(active))
            threading.Event().wait(0.02)
            active.pop()

    threads = [threading.Thread(target=work) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert seen == [1] * 5
