import json

from conftest import CONTRACTS
from jsonschema import Draft202012Validator

from linkgraph.model import Document, Fetched, FoundLink, RenderOptions
from linkgraph.render.graph_json import build
from linkgraph.render.html import page
from linkgraph.store import Store, Target
from linkgraph.urls import origin_of, source_id


def add(store, url, links=(), access="public", title="T"):
    source = store.ensure_source("web", origin_of(url))
    node = store.ensure_node(url, source, "page", url, origin="user", status="approved",
                             access=access)
    targets = [Target(u, source_id("web", origin_of(u)), "web", origin_of(u), "page", u,
                      FoundLink(u, anchor="go " + u)) for u in links]
    store.save_page(node.node_id, Fetched(url, url), Document(title=title, markdown="x"),
                    targets, complete=True)


def schema():
    contract = json.loads((CONTRACTS / "payloads.schema.json").read_text())
    return {"$ref": "#/$defs/graph", "$defs": contract["$defs"]}


def test_matches_schema_and_hides_private(tmp_path):
    store = Store.open(tmp_path)
    add(store, "https://e.com/a", ["https://e.com/p", "https://e.com/c?token=SECRET2"])
    add(store, "https://e.com/p", ["https://hidden.example/only-private"], access="private",
        title="PRIVATE TITLE")
    graph = build(store, RenderOptions())
    Draft202012Validator(schema()).validate(graph)
    text = json.dumps(graph)
    assert graph["hidden_private"] == 2
    assert "PRIVATE TITLE" not in text and "hidden.example" not in text and "SECRET2" not in text
    assert [n["id"] for n in graph["nodes"]] == sorted(n["id"] for n in graph["nodes"])
    assert "PRIVATE TITLE" in json.dumps(build(store, RenderOptions(include_private=True)))


def test_data_block_cannot_be_closed(tmp_path):
    store = Store.open(tmp_path)
    add(store, "https://e.com/a", title="</script><!--<script>alert(1)")
    text = page(build(store, RenderOptions()))
    data = text.split('id="graph-data">', 1)[1].split("</script>", 1)[0]
    assert "<" not in data and json.loads(data)["nodes"]


def test_viewer_never_builds_html_from_strings():
    from linkgraph.render.html import ASSETS
    source = (ASSETS / "viewer.js").read_text()
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "</script",
                   "eval(", "new Function"):
        assert banned not in source
