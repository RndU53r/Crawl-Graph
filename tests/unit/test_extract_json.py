import json

import pytest

from linkgraph.errors import LinkGraphError
from linkgraph.model import Fetched, Limits
from linkgraph.worker import extract_here


def run(body, url="https://e.com/a.json", limits=None, mime="application/json"):
    return extract_here(Fetched(url, url, body=body, mime=mime), limits or Limits())


def test_url_is_found_with_its_path():
    body = json.dumps({"items": [{}, {}, {}, {"url": "https://e.org/x"}]}).encode()
    link = run(body).links[0]
    assert (link.locator, link.anchor, link.position) == ("items[3].url", "url", "data")


def test_link_cap_and_lines():
    body = b'"https://e.org/1"\n"https://e.org/2"\n'
    document = run(body, "https://e.com/a.jsonl", Limits(max_json_links=1))
    assert len(document.links) == 1 and not document.links_complete


def test_large_document_becomes_an_outline():
    body = json.dumps({"rows": [{"text": "x" * 100}] * 3000}).encode()
    markdown = run(body).markdown
    assert "rows: array of 3000" in markdown and len(markdown) < 2000


@pytest.mark.parametrize("body", [b"{", b"[" * 100_000 + b"]" * 100_000])
def test_bad_or_deeply_nested_json(body):
    with pytest.raises(LinkGraphError) as caught:
        run(body)
    assert caught.value.code == "parse_error"
