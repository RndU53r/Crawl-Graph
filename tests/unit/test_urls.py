import json

import pytest
from conftest import CONTRACTS

from linkgraph import terms, urls

VECTORS = json.loads((CONTRACTS / "url_vectors.json").read_text())


@pytest.mark.parametrize("vector", VECTORS, ids=lambda v: v["in"][:60])
def test_contract_vectors(vector):
    if "error" in vector:
        with pytest.raises(ValueError, match=vector["error"]):
            urls.normalize_url(vector["in"])
    else:
        assert urls.normalize_url(vector["in"]) == vector["out"]


@pytest.mark.parametrize("raw", [v["in"] for v in VECTORS if "out" in v] + [
    "https://e.com/?%75tm_source=x&a=1", "https://e.com/a%2541?q=%%41", "https://e.com/%4%31",
    "https://e.com/%2e%2e/a", "https://e.com/a b?c d=é"])
def test_idempotent(raw):
    once = urls.normalize_url(raw)
    assert urls.normalize_url(once) == once


def test_encoded_tracking_parameter_is_removed():
    assert urls.normalize_url("https://e.com/?%75tm_source=x") == "https://e.com/"


@pytest.mark.parametrize("raw,code", [
    ("https://faß.de/", "bad_host"), ("https://" + "a" * 70 + ".com/", "bad_host"),
    ("https://exa mple.com/", "bad_host"), ("https://e.com:99999/", "bad_port")])
def test_bad_hosts_and_ports_have_a_reason(raw, code):
    with pytest.raises(ValueError, match=code):
        urls.normalize_url(raw)


def test_same_site_compares_whole_labels():
    assert urls.same_site("docs.example.com", "example.com")
    assert not urls.same_site("notexample.com", "example.com")
    assert not urls.same_site("", "example.com")


@pytest.mark.parametrize("raw,shown", [
    ("https://e.com/a?token=x&b=1", "https://e.com/a?b=1"),
    ("https://e.com/a?X-Amz-Signature=x&Code=y&my_api_key=z", "https://e.com/a"),
    ("https://u:p@e.com/a", "https://e.com/a"),
    ("https://e.com/cb#access_token=x&state=1", "https://e.com/cb#state=1"),
    ("notes/readme.md", "notes/readme.md"),
    ("notes/readme.md#setup", "notes/readme.md#setup"),
    ("https://e.com/?%74oken=x&access%5Ftoken=y&+key=z&a=1", "https://e.com/?a=1"),
    ("https://e.com/#/reset?token=x", "https://e.com/#/reset"),
    ("https://e.com/#!/cb?code=x&a=1", "https://e.com/#!/cb?a=1"),
    ("https://e.com/#%74oken=x", "https://e.com/"),
    ("ftp://u:p@e.com/f?sig=1", "ftp://e.com/f"),
    ("//u:p@e.com/f?token=1", "//e.com/f"),
    ("/relative?token=1&a=2", "/relative?a=2")])
def test_redaction(raw, shown):
    assert urls.redact_url(raw) == shown


def test_short_names_survive_tokenizing():
    assert terms.tokenize("The AI, Go and C# classes.") == ["ai", "go", "c#", "classe"]


@pytest.mark.parametrize("name", [
    "X-Goog-Signature", "X-Goog-Credential", "client_secret", "db_password", "request-signature",
    "jwt", "pwd", "sessionid", "AWSAccessKeyId", "GoogleAccessId"])
def test_more_secret_parameter_names_are_redacted(name):
    from linkgraph.urls import redact_url
    assert redact_url(f"https://e.com/a?{name}=S1&page=2") == "https://e.com/a?page=2"
