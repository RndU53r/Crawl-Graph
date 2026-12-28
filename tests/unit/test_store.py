import json
import platform
import stat

import pytest

from linkgraph import urls
from linkgraph.errors import LinkGraphError
from linkgraph.model import Document, Fetched, FoundLink
from linkgraph.store import Store, Target


@pytest.fixture
def store(tmp_path):
    opened = Store.open(tmp_path)
    yield opened
    opened.close()


def page(store, url, origin="user"):
    source = store.ensure_source("web", urls.origin_of(url))
    return store.ensure_node(url, source, "page", url, origin=origin, status="approved")


def target(url):
    origin = urls.origin_of(url)
    return Target(url, urls.source_id("web", origin), "web", origin, "page", url, FoundLink(url))


def save(store, node, links, *, text="hello world", complete=True):
    store.save_page(node.node_id, Fetched(node.fetch_ref, node.fetch_ref),
                    Document(title="T", markdown=text, body_without_links=text),
                    [target(u) for u in links], complete=complete)


A, B, C = "https://e.com/a", "https://e.com/b", "https://e.com/c"


def test_database_is_private(store, tmp_path):
    assert stat.S_IMODE((tmp_path / ".linkgraph").stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / ".linkgraph/graph.db").stat().st_mode) == 0o600


def test_incomplete_fetch_closes_nothing(store):
    node = page(store, A)
    save(store, node, [B])
    save(store, node, [], text="cut short", complete=False)
    assert [x["closed_at"] for x in store.links()] == [None]


def test_link_that_returns_makes_a_second_row(store):
    node = page(store, A)
    save(store, node, [B])
    save(store, node, [], text="gone")
    save(store, node, [B], text="back")
    rows = store.links()
    assert len(rows) == 2 and sum(r["closed_at"] is None for r in rows) == 1


def test_merge_keeps_one_open_link_with_summed_counts(store):
    source, one, two = page(store, A), page(store, B), page(store, C)
    save(store, source, [B, B, C])
    store.merge_nodes(one.node_id, two.node_id)
    rows = store.links(open_only=True)
    assert [(r["dst_id"], r["occurrences"]) for r in rows] == [(two.node_id, 3)]
    assert store.node_by_key(B).node_id == two.node_id


def test_crash_inside_save_leaves_old_page(store, monkeypatch):
    node = page(store, A)
    save(store, node, [B], text="old text")

    def boom(*_args, **_kwargs):
        raise RuntimeError("crash")

    monkeypatch.setattr(store, "_save_links", boom)
    with pytest.raises(RuntimeError):
        save(store, node, [C], text="new text")
    assert store.snapshot(node.node_id)["body_markdown"] == "old text"
    assert store.search("new") == []


def test_second_writer_is_refused(store):
    with store.lock():
        with pytest.raises(LinkGraphError) as caught, store.lock():
            pass
    assert caught.value.code == "workspace_locked"
    with store.lock():
        pass


def test_lock_of_a_dead_process_is_taken_over(store):
    store.lock().path.write_text(
        json.dumps({"pid": 2**22 + 1, "host": platform.node(), "time": 0}))
    with store.lock():
        pass


def test_expired_lease_returns_to_approved(tmp_path):
    clock = ["2026-01-01T00:00:00Z"]
    store = Store.open(tmp_path, clock=lambda: clock[0])
    node = page(store, A)
    store.mark_fetching(node.node_id)
    assert store.release_expired_leases() == 0
    clock[0] = "2026-01-01T00:11:00Z"
    assert store.release_expired_leases() == 1
    assert store.node(node.node_id).status == "approved"


def test_newer_schema_is_refused(tmp_path):
    store = Store.open(tmp_path)
    store.db.execute("UPDATE meta SET value='99' WHERE key='schema_version'")
    store.close()
    with pytest.raises(LinkGraphError) as caught:
        Store.open(tmp_path)
    assert caught.value.code == "newer_schema"


def test_planted_trigger_is_refused(tmp_path):
    store = Store.open(tmp_path)
    store.db.execute("CREATE TRIGGER t AFTER INSERT ON nodes BEGIN SELECT 1; END")
    store.close()
    with pytest.raises(LinkGraphError) as caught:
        Store.open(tmp_path)
    assert caught.value.code == "unsafe_workspace"


@pytest.mark.parametrize("fts", [True, False])
def test_search(store, fts):
    store.has_fts = fts
    node = page(store, A)
    save(store, node, [], text='rate limits 100% "quoted"')
    assert store.search('rate "quoted"') == [node.node_id]
    assert store.search("absent") == []


def test_planted_table_or_changed_schema_is_refused(tmp_path):
    for number, statement in enumerate((
            "CREATE TABLE extra(x)", "CREATE INDEX planted ON nodes(lower(title))",
            "ALTER TABLE goals ADD COLUMN x")):
        workspace = tmp_path / str(number)
        store = Store.open(workspace)
        store.db.execute(statement)
        store.close()
        with pytest.raises(LinkGraphError) as caught:
            Store.open(workspace)
        assert caught.value.code == "unsafe_workspace"


def test_migration_copies_the_database_first(tmp_path, monkeypatch):
    from linkgraph import store as module
    Store.open(tmp_path).close()
    step = "CREATE TABLE later(x);"
    monkeypatch.setattr(module, "SCHEMA_VERSION", 2)
    monkeypatch.setattr(module, "MIGRATIONS", {1: step})
    monkeypatch.setattr(module, "_SCHEMA", module._SCHEMA + step)
    Store.open(tmp_path).close()
    assert (tmp_path / ".linkgraph/graph.db.v1.bak").exists()


def test_private_access_is_sticky(store):
    page(store, A)
    source = store.ensure_source("web", urls.origin_of(A))
    store.ensure_node(A, source, "page", A, origin="user", status="approved", access="private")
    store.ensure_node(A, source, "page", A, origin="link", status="discovered")
    assert store.node_by_key(A).access == "private"


def test_forgetting_a_private_page_leaves_no_trace_of_its_links(store):
    node = page(store, A)
    store.update_node(node.node_id, access="private")
    save(store, node, [B])
    assert store.private_only_targets() == {store.node_by_key(B).node_id}
    store.forget(node.node_id)
    assert store.nodes() == []
