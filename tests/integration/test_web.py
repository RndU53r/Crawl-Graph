import pytest

from linkgraph.errors import LinkGraphError
from linkgraph.fetchers.web import WebFetcher, sniff
from linkgraph.model import Limits, SourceRef
from linkgraph.net.client import Client
from linkgraph.net.robots import HostPacer, Robots

LIMITS = Limits(host_delay=0, tries=1)


def fetcher(guard, **kwargs):
    client = Client(LIMITS, guard)
    return WebFetcher(client, Robots(client), HostPacer(), **kwargs)


def get(site, guard, path, **ref):
    return fetcher(guard).fetch(SourceRef("n_1", "web", site.url + path, **ref), LIMITS)


def code_of(call):
    with pytest.raises(LinkGraphError) as caught:
        call()
    return caught.value.code


@pytest.mark.parametrize("status,code", [(401, "http_401"), (403, "forbidden"),
                                         (404, "not_found"), (410, "http_4xx"),
                                         (500, "http_5xx")])
def test_status_codes(site, guard, status, code):
    site.add("/a", "x", status=status)
    assert code_of(lambda: get(site, guard, "/a")) == code


def test_bytes_win_over_a_wrong_header(site, guard):
    site.add("/a", "<!DOCTYPE html><title>t</title>", content_type="text/plain")
    fetched = get(site, guard, "/a")
    assert fetched.mime == "text/html" and "type_mismatch" in fetched.warnings


def test_binary_types_are_not_read(site, guard):
    site.add("/a", "x", content_type="image/png")
    assert code_of(lambda: get(site, guard, "/a")) == "unsupported_type"


def test_conditional_request(site, guard):
    site.add("/a", "x", headers={"ETag": '"1"'})
    assert get(site, guard, "/a").etag == '"1"'
    assert get(site, guard, "/a", etag='"1"').not_modified


def test_robots_override_is_only_for_the_named_node(site, guard):
    site.add("/robots.txt", "User-agent: *\nDisallow: /\n", content_type="text/plain")
    site.add("/a", "x", content_type="text/plain")
    assert code_of(lambda: get(site, guard, "/a")) == "robots_blocked"
    insisting = fetcher(guard, ignore_robots=frozenset({"n_1"}))
    assert "robots_overridden" in insisting.fetch(
        SourceRef("n_1", "web", site.url + "/a"), LIMITS).warnings
    assert code_of(lambda: insisting.fetch(
        SourceRef("n_2", "web", site.url + "/a"), LIMITS)) == "robots_blocked"


def test_sniff():
    assert sniff("", b"%PDF-1.7", "/x") == ("application/pdf", False)
    assert sniff("text/plain", b"# t", "/README.md") == ("text/markdown", False)
