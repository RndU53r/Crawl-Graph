import pytest
from server import html

from linkgraph.config import Config
from linkgraph.model import Limits
from linkgraph.pipeline import Pipeline
from linkgraph.render import render_all
from linkgraph.store import Store

WORDS = "plain words about limits " * 20


@pytest.fixture
def run(site, guard, tmp_path):
    ws = tmp_path / "ws"
    pipe = Pipeline(Store.open(ws), Config(limits=Limits(host_delay=0, tries=1)), ws, guard)

    def crawl(path, body):
        site.add(path, html(path.strip("/"), f"<main>{body}<p>{WORDS}</p></main>"))
        pipe.crawl([site.url + path])
        result = render_all(pipe.store, ws)
        return result

    crawl.pipe, crawl.ws, crawl.url = pipe, ws, site.url
    return crawl


def note(run, path):
    node = run.pipe.store.node_by_key(run.url + path)
    return run.ws / node.note_path


def test_user_text_survives_and_older_note_gains_a_wikilink(run):
    run("/a", '<a href="/b">to b</a> <a href="/c?token=SECRET1">to c</a>')
    first = note(run, "/a")
    assert "SECRET1" not in first.read_text() and "## Other links" in first.read_text()
    first.write_text(first.read_text() + "\nmy own thoughts\n")
    run("/b", "")
    text = first.read_text()
    assert text.endswith("\nmy own thoughts\n")
    assert "## Links to pages you have read\n- [[pages/site.test/" in text


def test_a_changed_or_foreign_file_is_never_touched(run):
    (run.ws).mkdir(exist_ok=True)
    (run.ws / "Suggestions.md").write_text("mine")
    result = run("/a", "")
    assert "Suggestions.md" in result.conflicts
    assert (run.ws / "Suggestions.md").read_text() == "mine"
    path = note(run, "/a")
    edited = path.read_text().replace("plain words", "EDITED", 1)
    path.write_text(edited)
    again = render_all(run.pipe.store, run.ws)
    assert str(path.relative_to(run.ws)) in again.conflicts and path.read_text() == edited


def test_rendering_twice_changes_no_bytes(run):
    run("/a", '<a href="/b">b</a>')
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns)
              for p in run.ws.rglob("*") if p.is_file() and ".linkgraph" not in p.parts}
    result = render_all(run.pipe.store, run.ws)
    assert result.written == [] and result.conflicts == []
    assert before == {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in before}


def test_hostile_title_and_anchor(run):
    run("/a", '<a href="/b">]] [[x]] | `$= 1` &lt;img src=x&gt;</a>')
    text = note(run, "/a").read_text()
    assert "[[x" not in text and "<img" not in text and "`$=" not in text


def test_note_folder_cannot_be_a_link_out_of_the_workspace(run, tmp_path):
    from linkgraph.errors import LinkGraphError
    run.ws.mkdir(exist_ok=True)
    (tmp_path / "elsewhere").mkdir()
    (run.ws / "pages").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(LinkGraphError):
        run("/a", "")
    assert list((tmp_path / "elsewhere").rglob("*.md")) == []


def test_front_matter_and_goal_are_inert_and_redacted(run):
    run.pipe.store.set_goal("see https://e.com/?token=GOALSECRET")
    site_title = "<%* tp.x %> [[y]] `$= 1` https://e.com/?token=TITLESECRET"
    run("/a", "")
    node = run.pipe.store.node_by_key(run.url + "/a")
    run.pipe.store.update_node(node.node_id, title=site_title)
    path = run.ws / node.note_path
    path.unlink()
    run.pipe.store.disown(node.note_path)
    render_all(run.pipe.store, run.ws)
    text = path.read_text()
    assert "<%" not in text and "[[y" not in text and "`$=" not in text
    assert "TITLESECRET" not in text
    assert "GOALSECRET" not in (run.ws / "Start here.md").read_text()


@pytest.mark.parametrize("text", [
    "https://e.com/a(1)?token=S1", "https://e.com/a[1]?token=S1", "https://e.com/it's?token=S1",
    "(see https://e.com/?token=S1).", "[a](https://e.com/?token=S1)[b](https://e.com/?key=S1)"])
def test_redaction_in_running_text(text):
    from linkgraph.render.common import redact_text
    assert "S1" not in redact_text(text)


@pytest.mark.parametrize("text", [
    "https://a.example/x`,`https://b.example/?token=S1", "(https://a.example)(https://b.example/?key=S1)",
    "'https://a.example','https://b.example/?password=S1'",
    "https://a.example/r?u=https://b.example/?token=S1",
    "https://a.example/?u=https://b.example/x&token=S1"])
def test_redaction_of_joined_and_nested_addresses(text):
    from linkgraph.render.common import redact_text
    assert "S1" not in redact_text(text)


def test_redaction_is_quick_on_long_punctuation():
    import time

    from linkgraph.render.common import redact_text
    started = time.monotonic()
    redact_text("https://e.com/" + ")." * 500_000)
    redact_text("?a" * 200_000)
    assert time.monotonic() - started < 2
