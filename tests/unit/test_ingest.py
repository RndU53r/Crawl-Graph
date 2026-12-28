import json
import socket

import pytest

from linkgraph.errors import LinkGraphError
from linkgraph.fetchers import ingest
from linkgraph.model import Limits

GOOD = {"url": "https://intra.example/p", "content": "# Hi", "content_type": "text/markdown",
        "via": "browser", "links": [{"url": "https://e.org/a", "anchor": "A"}]}


def test_payload_is_private_by_default(monkeypatch):
    def forbidden(*_a, **_k):
        raise AssertionError("ingest must not use the network")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    payload = ingest.parse(GOOD, Limits())
    assert payload.access == "private" and not payload.links_complete
    assert ingest.IngestFetcher(payload).fetch(None, Limits()).via == "browser"


@pytest.mark.parametrize("change", [
    {"cookies": "a=b"}, {"url": "file:///etc/passwd"}, {"content_type": "application/pdf"},
    {"via": "http"}, {"links": [{"url": "x", "headers": {}}]}, {"links_complete": "yes"},
    {"content": 3}, {"access": "secret"}])
def test_bad_payloads(change):
    with pytest.raises(LinkGraphError) as caught:
        ingest.parse(GOOD | change, Limits())
    assert caught.value.code == "invalid_payload"


def test_size_limit_and_file_reading(tmp_path):
    with pytest.raises(LinkGraphError) as caught:
        ingest.parse(GOOD | {"content": "x" * 11}, Limits(max_text_bytes=10))
    assert caught.value.code == "too_large"
    path = tmp_path / "in.json"
    path.write_text(json.dumps(GOOD))
    assert ingest.read(path, Limits()).url == GOOD["url"]
    path.write_text("[" * 100_000)
    with pytest.raises(LinkGraphError):
        ingest.read(path, Limits())
    with pytest.raises(LinkGraphError):
        ingest.read(tmp_path, Limits())
