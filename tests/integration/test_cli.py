import json
import sqlite3
import zipfile

import pytest
from server import html

from linkgraph.cli import main, workspace_path

WORDS = "plain words about rate limits " * 20


@pytest.fixture
def lg(capsys, guard, tmp_path):
    ws = tmp_path / "ws"

    def run(*args, workspace=ws):
        code = main([*args, "--workspace", str(workspace)], guard=guard)
        out = capsys.readouterr().out
        assert out.count("\n") == 1
        return code, json.loads(out)

    run.ws, run.tmp = ws, tmp_path
    return run


def three(site):
    for name, other in (("a", "b"), ("b", "c"), ("c", "a")):
        site.add(f"/{name}", html(name, f'<main><p>{WORDS}</p><a href="/{other}">{other}</a> '
                                        f'<a href="/more?token=SECRET9">more</a></main>'))
    return [f"{site.url}/{n}" for n in "abc"]


def test_one_command_makes_notes_and_graph(lg, site):
    code, out = lg("crawl", *three(site), "--goal", "rate limits")
    assert code == 0 and out["summary"] == "Read 3 page(s)."
    assert (lg.ws / "graph.html").is_file() and (lg.ws / "Start here.md").is_file()
    assert len(list((lg.ws / "pages/site.test").glob("*.md"))) == 3
    assert "SECRET9" not in json.dumps(out)
    for path in lg.ws.rglob("*"):
        if path.is_file() and ".linkgraph" not in path.parts:
            assert "SECRET9" not in path.read_text(), path


def test_every_command_prints_one_object(lg, site):
    url = three(site)[0]
    lg("crawl", url)
    for args in (["status"], ["show", url], ["search", "rate"], ["goal", "limits"], ["graph"],
                 ["fetch"], ["refresh"], ["refresh", "--older-than", "7d"], ["doctor"], ["--help"]):
        code, out = lg(*args)
        assert code == 0 and out["ok"], (args, out)
    assert lg("search", "rate")[1]["data"]["results"][0]["title"] == "a"


@pytest.mark.parametrize("args,code,error", [
    ([], 2, "usage"), (["nope"], 2, "usage"), (["crawl"], 2, "usage"),
    (["show", "x"], 1, "not_found"), (["refresh", "--older-than", "soon"], 2, "usage"),
    (["ingest", "--file", "/nope"], 1, "invalid_payload"), (["import", "/nope"], 1, "not_found"),
    (["fetch", "--ignore-robots", "n_1"], 2, "usage")])
def test_errors_are_json_too(lg, args, code, error):
    got, out = lg(*args)
    assert (got, out["error"], out["ok"]) == (code, error, False)


def test_read_commands_do_not_create_a_workspace(lg):
    assert lg("status")[1]["summary"] == "No workspace yet." and not lg.ws.exists()


def test_failures_give_exit_3_and_lock_gives_4(lg, site):
    code, out = lg("crawl", site.url + "/missing")
    assert code == 3 and out["failed"][0]["code"] == "not_found"
    from linkgraph.store import Store
    store = Store.open(lg.ws)
    with store.lock():
        assert lg("crawl", site.url + "/x")[0] == 4


def test_workspace_is_never_taken_from_a_parent_folder(tmp_path, monkeypatch):
    (tmp_path / "planted" / ".linkgraph").mkdir(parents=True)
    (tmp_path / "planted" / "sub").mkdir()
    monkeypatch.chdir(tmp_path / "planted" / "sub")
    assert workspace_path(None) == tmp_path / "default-workspace"


def test_ingest_and_private_export(lg, site):
    lg("crawl", three(site)[0])
    payload = lg.tmp / "p.json"
    payload.write_text(json.dumps({
        "url": "https://intra.example/p", "title": "PRIVATETITLE", "via": "browser",
        "content": "PRIVATEBODY [s](https://secret-target.example/x)",
        "content_type": "text/markdown",
        "links": [{"url": "https://secret-target.example/y"}]}))
    assert lg("ingest", "--file", str(payload))[0] == 0
    target = lg.tmp / "out.zip"
    code, out = lg("export", "--out", str(target))
    assert code == 0 and out["data"]["left_out"] == 3
    with zipfile.ZipFile(target) as archive:
        everything = b"".join(archive.read(n) for n in archive.namelist())
        names = archive.namelist()
    for secret in (b"PRIVATEBODY", b"PRIVATETITLE", b"secret-target", b"SECRET9",
                   str(lg.tmp).encode()):
        assert secret not in everything
    assert ".linkgraph/graph.db" in names and "graph.html" in names
    assert lg("export", "--out", str(target))[1]["error"] == "file_exists"
    code, out = lg("export", "--out", str(lg.tmp / "all.zip"), "--include-private")
    assert out["data"]["left_out"] == 0


def test_round_trip_grants_no_permission(lg, site, tmp_path):
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "r.md").write_text("see [o](o.md) folder words")
    (folder / "o.md").write_text("other folder words")
    lg("crawl", three(site)[0], str(folder), "--goal", "limits")
    lg("export", "--out", str(tmp_path / "x.zip"))
    second = tmp_path / "second"
    code, out = lg("import", str(tmp_path / "x.zip"), workspace=second)
    assert code == 0 and out["data"]["pages"] == 4, out
    db = sqlite3.connect(second / ".linkgraph/graph.db")
    assert db.execute("SELECT DISTINCT origin FROM nodes").fetchall() in (
        [("link",)], [("container",), ("link",)], [("link",), ("container",)])
    assert db.execute("SELECT root_ref FROM sources WHERE kind='folder'").fetchall() \
        == [("imported:docs",)]
    (folder / "o.md").write_text("changed on disk")
    before = len(site.requests)
    code, out = lg("refresh", workspace=second)
    assert {f["code"] for f in out["failed"]} == {"not_approved"} and len(site.requests) == before
    assert lg("search", "folder", workspace=second)[1]["summary"] == "2 page(s) match."
    # Importing the same file again changes nothing.
    assert lg("import", str(tmp_path / "x.zip"), workspace=second)[1]["data"]["pages"] == 0
    # Once the user names the page, it becomes theirs to refresh.
    assert lg("crawl", site.url + "/a", workspace=second)[1]["data"]["read"] == []
    assert lg("refresh", workspace=second)[1]["summary"].startswith("Checked 1")


def test_forget_needs_yes_and_keeps_user_text(lg, site):
    urls = three(site)
    lg("crawl", *urls[:2])
    first = next((lg.ws / "pages/site.test").glob("a--*.md"))
    second = next((lg.ws / "pages/site.test").glob("b--*.md"))
    assert lg("forget", urls[0])[0] == 2 and first.exists()
    assert lg("forget", urls[0], "--yes")[0] == 0 and not first.exists()
    second.write_text(second.read_text() + "keep me\n")
    code, out = lg("forget", urls[1], "--yes")
    assert second.exists() and "kept" in out["summary"]


def test_lists_are_capped(lg, tmp_path):
    folder = tmp_path / "many"
    folder.mkdir()
    for i in range(25):
        (folder / f"{i:02}.md").write_text("word")
    out = lg("crawl", str(folder))[1]
    assert len(out["data"]["read"]) == 20 and out["data"]["more"]["read"] == 6
