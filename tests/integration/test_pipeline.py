import pytest
from server import html

from linkgraph.config import Config
from linkgraph.model import Limits
from linkgraph.pipeline import Pipeline
from linkgraph.store import Store

FAST = Config(limits=Limits(host_delay=0, tries=1))
WORDS = "plain words about rate limits " * 40


@pytest.fixture
def ws(tmp_path):
    return tmp_path / "ws"


def pipeline(ws, guard):
    return Pipeline(Store.open(ws), FAST, ws, guard)


def page(site, path, links=(), extra="", title="T"):
    body = f"<main><p>{WORDS}</p>" + "".join(f'<a href="{u}">{u}</a> ' for u in links) \
        + extra + "</main>"
    site.add(path, html(title, body))


def test_only_given_pages_are_read(site, guard, ws):
    page(site, "/a", ["/b", "/c"])
    run = pipeline(ws, guard)
    report = run.crawl([site.url + "/a"], goal="rate limits")
    assert len(report.read) == 1 and site.paths() == ["/a"]
    linked = run.store.node_by_key(site.url + "/b")
    assert linked.status == "discovered" and linked.depth == 1
    refused = run.fetch_approved([linked.node_id])
    assert refused.failed[0]["code"] == "not_approved" and site.paths() == ["/a"]


def test_crawling_twice_makes_no_page_requests(site, guard, ws):
    page(site, "/a", ["/b"])
    pipeline(ws, guard).crawl([site.url + "/a"])
    before = len(site.requests)
    again = pipeline(ws, guard).crawl([site.url + "/a"])
    assert len(again.already_known) == 1 and len(site.requests) == before


def test_redirect_and_canonical_identity(site, guard, ws):
    site.redirect("/old", "/new?view=1")
    page(site, "/new", extra='<link rel="canonical" href="/new">')
    run = pipeline(ws, guard)
    run.crawl([site.url + "/old"])
    node = run.store.node_by_key(site.url + "/old")
    assert node.node_key == site.url + "/new" and node.status == "fetched"
    assert run.store.node_by_key(site.url + "/new?view=1").node_id == node.node_id


@pytest.mark.parametrize("claim", ["/important", "/", "/a?admin=1"])
def test_canonical_cannot_speak_for_another_page(site, guard, ws, claim):
    page(site, "/a", extra=f'<link rel="canonical" href="{claim}">')
    run = pipeline(ws, guard)
    run.crawl([site.url + "/a"])
    assert run.store.nodes("fetched")[0].node_key == site.url + "/a"
    assert run.store.node_by_key(site.url + claim) is None


def test_canonical_never_takes_over_a_known_page(site, guard, ws):
    page(site, "/b")
    page(site, "/b/index.html", extra='<link rel="canonical" href="/b">')
    run = pipeline(ws, guard)
    run.crawl([site.url + "/b", site.url + "/b/index.html"])
    assert len(run.store.nodes("fetched")) == 2


def test_redirect_onto_a_known_page_merges(site, guard, ws):
    page(site, "/a", ["/b"])
    site.redirect("/short", "/a")
    run = pipeline(ws, guard)
    run.crawl([site.url + "/a", site.url + "/short"])
    assert len([n for n in run.store.nodes("fetched")]) == 1


def test_login_form_is_not_saved(site, guard, ws):
    site.add("/a", html("Sign in", '<input type="password">secret greeting'))
    run = pipeline(ws, guard)
    report = run.crawl([site.url + "/a"])
    node = run.store.node_by_key(site.url + "/a")
    assert node.status == "needs_login" and node.current_snapshot_id is None
    assert report.needs_help[0]["help"] == "login"


def test_javascript_shell_is_saved_and_flagged(site, guard, ws):
    site.add("/a", html("App", '<div id="root"></div><script></script>'))
    report = pipeline(ws, guard).crawl([site.url + "/a"])
    assert report.needs_help[0]["help"] == "browser"


def test_refresh_304_moves_only_the_check_time(site, guard, ws):
    site.add("/a", html("T", WORDS + '<a href="/b">b</a>'), headers={"ETag": '"v1"'})
    run = pipeline(ws, guard)
    run.crawl([site.url + "/a"])
    node = run.store.node_by_key(site.url + "/a")
    run.store.db.execute("UPDATE snapshots SET last_checked_at='2000-01-01T00:00:00Z'")
    before = run.store.snapshot(node.node_id)
    run.refresh()
    after = run.store.snapshot(node.node_id)
    assert after["last_checked_at"] > before["last_checked_at"]
    assert {k: v for k, v in after.items() if k != "last_checked_at"} \
        == {k: v for k, v in before.items() if k != "last_checked_at"}


def test_failed_refresh_keeps_the_page_and_its_links(site, guard, ws):
    page(site, "/a", ["/b"])
    run = pipeline(ws, guard)
    run.crawl([site.url + "/a"])
    site.add("/a", "gone", status=404)
    report = run.refresh()
    assert report.failed[0]["code"] == "not_found"
    assert run.store.node_by_key(site.url + "/a").status == "fetched"
    assert len(run.store.links(open_only=True)) == 1


def test_interrupted_run_resumes(site, guard, ws, monkeypatch):
    for name in "abc":
        page(site, f"/{name}", ["/d"])
    urls = [f"{site.url}/{n}" for n in "abc"]
    run = pipeline(ws, guard)
    real, calls = run.store.save_page, []

    def crash_on_second(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return real(*args, **kwargs)

    monkeypatch.setattr(run.store, "save_page", crash_on_second)
    with pytest.raises(KeyboardInterrupt):
        run.crawl(urls)
    assert len(run.store.nodes("fetched")) == 1
    run.store.db.execute("UPDATE nodes SET lease_until='2000-01-01T00:00:00Z' "
                         "WHERE status='fetching'")
    resumed = pipeline(ws, guard)
    resumed.fetch_approved()
    assert len(resumed.store.nodes("fetched")) == 3
    assert len(resumed.store.links(open_only=True)) == 3


def test_folder_crawl_links_files(tmp_path, ws, guard):
    root = tmp_path / "docs"
    (root / "sub").mkdir(parents=True)
    (root / "README.md").write_text("# Home\nSee [a](sub/a.md) and [[b]] and [[nothing]].")
    (root / "sub" / "a.md").write_text("[up](../README.md) [web](https://e.org/x) [out](../../x.md)")
    (root / "b.md").write_text("b")
    run = pipeline(ws, guard)
    report = run.crawl([str(root)])
    assert len(report.read) == 4 and not report.failed
    titles = {n.node_id: n.fetch_ref for n in run.store.nodes()}
    edges = {(titles[x["src_id"]], titles[x["dst_id"]]) for x in run.store.links()
             if x["kind"] == "links_to"}
    assert edges == {("README.md", "sub/a.md"), ("README.md", "b.md"),
                     ("sub/a.md", "README.md"), ("sub/a.md", "https://e.org/x")}
    assert any("unresolved_wikilink" in w for w in report.warnings)


def test_folder_over_the_limit_asks_first(tmp_path, ws, guard):
    root = tmp_path / "many"
    (root / "big").mkdir(parents=True)
    for i in range(3):
        (root / "big" / f"{i}.md").write_text("x")
    run = pipeline(ws, guard)
    report = run.crawl([str(root)], max_files=2)
    assert report.needs_help[0]["largest"] == [{"folder": "big", "files": 3}]
    assert not run.store.files_of(run.store.nodes()[0].source_id)
    assert len(pipeline(ws, guard).crawl([str(root)], max_files=5).read) == 4


def test_single_file_and_refusals(tmp_path, ws, guard):
    (tmp_path / "one.md").write_text("one")
    (tmp_path / ".env").write_text("A=1")
    report = pipeline(ws, guard).crawl(
        [str(tmp_path / "one.md"), str(tmp_path / ".env"), "file:///etc/passwd", "/"])
    assert len(report.read) == 1
    assert [f["code"] for f in report.failed] == ["secret_file", "usage", "outside_root"]


def test_repository(tmp_path, site, guard, ws):
    import subprocess
    work = tmp_path / "work"
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    (work / "README.md").write_text("See [g](g.md)")
    (work / "g.md").write_text("g")
    (work / "a.py").write_text("x")
    subprocess.run(["git", "-C", str(work), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(work), "-c", "user.name=t", "-c", "user.email=t@e.com",
                    "-c", "commit.gpgsign=false", "commit", "-qm", "1"], check=True)
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(tmp_path / "srv/r.git")],
                   check=True)
    site.git_root = tmp_path / "srv"
    url = site.url + "/git/r.git"
    run = pipeline(ws, guard)
    report = run.crawl([url])
    assert len(report.read) == 3 and not report.failed
    container = run.store.node_by_key("repo:" + url.removesuffix(".git"))
    assert "Python: 1 code file(s)" in run.store.snapshot(container.node_id)["body_markdown"]
    again = run.refresh()
    assert again.already_known == [container.node_id] and not again.read


def test_ingest_never_grants_permission_to_fetch(ws, guard):
    from linkgraph.fetchers import ingest
    run = pipeline(ws, guard)
    payload = ingest.parse({"url": "https://intra.example/p", "content": "# Private",
                            "content_type": "text/markdown", "via": "browser",
                            "links": [{"url": "https://e.org/x"}]}, Limits())
    run.ingest(payload)
    node = run.store.node_by_key("https://intra.example/p")
    assert (node.status, node.access, node.origin) == ("fetched", "private", "link")
    assert not run.policy.may_fetch(node)
    assert run.refresh().needs_help[0]["code"] == "ingested"
