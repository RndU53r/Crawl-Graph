import time

import pytest
from server import gzipped, slow

from linkgraph.errors import LinkGraphError
from linkgraph.model import Limits
from linkgraph.net.client import USER_AGENT, Client


def client(guard, **limits):
    return Client(Limits(**limits), guard, sleep=lambda _s: None)


def code_of(call):
    with pytest.raises(LinkGraphError) as caught:
        call()
    return caught.value.code


def test_get_sends_no_cookies_and_a_plain_agent(site, guard):
    site.add("/a", "hello")
    reply = client(guard).get(site.url + "/a", max_bytes=100)
    headers = site.requests[0][1]
    assert reply.body == b"hello" and headers["User-Agent"] == USER_AGENT
    assert "Cookie" not in headers and "Referer" not in headers


def test_a_dead_first_address_does_not_fail_the_site(site, guard):
    site.add("/a", "hello")
    guard.answers["site.test"] = ["127.0.0.2", "127.0.0.1"]     # nothing answers on the first
    guard.allows = lambda host, address: host == "site.test"
    reply = client(guard, connect_timeout=.3).get(site.url + "/a", max_bytes=100)
    assert reply.body == b"hello"


def test_redirect_is_followed_and_recorded(site, guard):
    site.redirect("/a", "/b")
    site.add("/b", "done")
    reply = client(guard).get(site.url + "/a", max_bytes=100)
    assert reply.final_url == site.url + "/b" and len(reply.redirects) == 1


@pytest.mark.parametrize("target", ["http://127.0.0.1:8000/x", "http://169.254.169.254/latest",
                                    "http://[64:ff9b::7f00:1]/", "file:///etc/passwd"])
def test_redirect_to_a_private_address_is_refused(site, guard, target):
    site.redirect("/a", target)
    assert code_of(lambda: client(guard).get(site.url + "/a", max_bytes=100)) == "private_address"


def test_changing_resolver_cannot_move_the_connection(site, guard):
    """The address that was checked is the address connected to, with one lookup."""
    lookups = []

    class Rebinding(type(guard)):
        def resolve(self, host, port):
            lookups.append(host)
            return ["127.0.0.1"] if len(lookups) == 1 else ["10.0.0.1"]

    site.add("/a", "ok")
    assert client(Rebinding()).get(site.url + "/a", max_bytes=10).body == b"ok"
    assert len(lookups) == 1
    assert code_of(lambda: client(Rebinding()).get(site.url + "/a", max_bytes=10)) is not None


def test_compressed_bomb_stops_at_the_limit(site, guard):
    site.add("/big", gzipped(b"0" * 5_000_000), headers={"Content-Encoding": "gzip"})
    reply = client(guard).get(site.url + "/big", max_bytes=1000)
    assert reply.truncated and len(reply.body) == 1000


def test_redirect_limit(site, guard):
    site.redirect("/loop", "/loop")
    assert code_of(lambda: client(guard).get(site.url + "/loop", max_bytes=10)) \
        == "too_many_redirects"


def test_login_redirect(site, guard):
    site.redirect("/a", "/account/login?next=a")
    assert code_of(lambda: client(guard).get(site.url + "/a", max_bytes=10)) == "login_redirect"


def test_429_is_retried_then_reported(site, guard):
    site.add("/busy", "no", status=429, headers={"Retry-After": "1"})
    assert code_of(lambda: client(guard).get(site.url + "/busy", max_bytes=10)) == "rate_limited"
    assert len(site.requests) == 3


def test_5xx_is_retried_and_returned(site, guard):
    site.add("/down", "no", status=503)
    assert client(guard).get(site.url + "/down", max_bytes=10).status == 503
    assert len(site.requests) == 3


def test_whole_request_timeout(site, guard):
    site.pages["/slow"] = slow(1.0)
    started = time.monotonic()
    fast = client(guard, total_timeout=0.2, tries=1)
    assert code_of(lambda: fast.get(site.url + "/slow", max_bytes=10)) == "timeout"
    assert time.monotonic() - started < 0.9


def test_https_to_http_redirect_is_refused(guard, monkeypatch):
    from linkgraph.net.client import Response
    reader = client(guard)
    monkeypatch.setattr(reader, "_once", lambda url, *a: Response(
        302, {"location": "http://site.test:8080/"}, b"", url))
    assert code_of(lambda: reader.get("https://site.test:8443/", max_bytes=10)) \
        == "insecure_redirect"


def test_proxy_refuses_private_names(guard, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    for url in ("http://127.0.0.1:8000/", "http://localhost:8000/", "http://10.1.2.3/"):
        assert code_of(lambda u=url: client(guard).get(u, max_bytes=10)) == "private_address"


@pytest.mark.parametrize("url", ["http://intranet/", "http://db.internal/", "http://x.corp/",
                                 "http://printer.local/"])
def test_proxy_refuses_internal_looking_names(guard, monkeypatch, url):
    class Silent(type(guard)):
        def resolve(self, host, port):
            raise LinkGraphError("dns_error", "no local DNS")

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    assert code_of(lambda: client(Silent()).get(url, max_bytes=10)) == "private_address"


def test_only_http_proxies_are_used(guard, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "https://u:secret@127.0.0.1:9")
    assert code_of(lambda: client(guard).get("http://site.test:8080/", max_bytes=10)) \
        == "network_blocked"
