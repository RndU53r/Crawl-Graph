"""The ``lg`` command. Each run prints exactly one JSON object to stdout."""
import argparse
import importlib.metadata
import json
import os
import re
import shutil
import sqlite3
import sys
import traceback
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import __version__, bundle
from .config import load
from .errors import LinkGraphError
from .fetchers import ingest as ingesting
from .model import RenderOptions
from .net.guard import Guard
from .pipeline import Pipeline, Report
from .render import render_all
from .render.common import redact_text, web_url
from .sanitize import clean_inline
from .store import Store
from .suggest import judge as judging
from .suggest.assess import assess

_LIST_LIMIT = 20
_EXIT = {"usage": 2, "workspace_locked": 4}
_PACKAGES = ("beautifulsoup4", "markdownify", "pypdf", "pathspec", "protego", "soupsieve")


class _Parser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        # "--ignore-r" must not work: the approval hook looks for the full option names.
        super().__init__(*args, **{**kwargs, "allow_abbrev": False})

    def error(self, message):
        raise LinkGraphError("usage", message)

    def exit(self, status=0, message=None):
        raise LinkGraphError("usage", message or "Nothing to do")


def build_parser() -> argparse.ArgumentParser:
    shared = _Parser(add_help=False)
    shared.add_argument("--workspace", default=argparse.SUPPRESS,
                        help="workspace folder (default: $LINKGRAPH_HOME or ~/LinkGraph)")
    shared.add_argument("--detail", choices=("short", "full"), default=argparse.SUPPRESS)
    parser = _Parser(prog="lg", parents=[shared], description="Read links and files into notes "
                                                              "and a graph.")
    commands = parser.add_subparsers(dest="command", parser_class=_Parser)

    def add(name, text):
        return commands.add_parser(name, parents=[shared], help=text)

    crawl = add("crawl", "read the given links, files or folders")
    crawl.add_argument("refs", nargs="+")
    crawl.add_argument("--goal")
    crawl.add_argument("--max-files", type=int)
    add("ingest", "save content read another way").add_argument("--file", required=True)
    fetch = add("fetch", "read approved pages")
    fetch.add_argument("ids", nargs="*")
    fetch.add_argument("--limit", type=int)
    fetch.add_argument("--ignore-robots", action="append", default=[], metavar="ID")
    refresh = add("refresh", "look for changes in pages already read")
    refresh.add_argument("ids", nargs="*")
    refresh.add_argument("--older-than", metavar="7d")
    add("suggest", "say whether to read more and rank the links").add_argument(
        "--limit", type=int, default=20)
    add("judge", "store Claude's judgement").add_argument("--file", required=True)
    add("approve", "approve suggestions by number").add_argument("numbers", nargs="+")
    add("dismiss", "decline suggestions by number").add_argument("numbers", nargs="+")
    add("status", "what is in the workspace")
    add("show", "one page: id, URL or note path").add_argument("ref")
    add("search", "find read pages").add_argument("words")
    add("goal", "set or change the goal").add_argument("text")
    add("graph", "rebuild notes and graph").add_argument("--include-private", action="store_true")
    export = add("export", "write the workspace to a ZIP")
    export.add_argument("--out")
    export.add_argument("--include-private", action="store_true")
    add("import", "merge an exported ZIP").add_argument("file")
    forget = add("forget", "remove one page and its note")
    forget.add_argument("ref")
    forget.add_argument("--yes", action="store_true")
    add("doctor", "check the installation")
    return parser


def workspace_path(given: str | None) -> Path:
    """--workspace, then LINKGRAPH_HOME, then ~/LinkGraph. Never a parent folder (N3)."""
    chosen = given or os.environ.get("LINKGRAPH_HOME") or "~/LinkGraph"
    return Path(chosen).expanduser().resolve()


def _age(text: str | None) -> timedelta | None:
    if text is None:
        return None
    found = re.fullmatch(r"(\d{1,5})([hdw])", text)
    if not found:
        raise LinkGraphError("usage", "--older-than takes a number and h, d or w, such as 7d")
    return timedelta(**{{"h": "hours", "d": "days", "w": "weeks"}[found[2]]: int(found[1])})


class _App:
    def __init__(self, args, guard):
        self.args = args
        self.guard = guard or Guard()
        self.workspace = workspace_path(getattr(args, "workspace", None))
        self.full = getattr(args, "detail", "short") == "full"
        self.config = load(self.workspace / ".linkgraph" / "config.json")
        self.out = {"ok": True, "command": args.command, "workspace": str(self.workspace),
                    "summary": "", "data": {}, "warnings": [], "failed": [], "needs_help": [],
                    "next": []}
        self.exit = 0

    # -- helpers ---------------------------------------------------------------

    def capped(self, name: str, items: list) -> list:
        if self.full or len(items) <= _LIST_LIMIT:
            return items
        self.out["data"].setdefault("more", {})[name] = len(items) - _LIST_LIMIT
        return items[:_LIST_LIMIT]

    def open(self, create: bool = True) -> Store | None:
        if not create and not (self.workspace / ".linkgraph" / "graph.db").exists():
            self.out["summary"] = "No workspace yet."
            return None
        return Store.open(self.workspace)

    def pipeline(self, store, **extra) -> Pipeline:
        return Pipeline(store, self.config, self.workspace, self.guard, **extra)

    def render(self, store, include_private: bool = False) -> None:
        result = render_all(store, self.workspace, RenderOptions(include_private=include_private))
        self.out["warnings"] += [f"note_conflict: {path}" for path in result.conflicts]
        self.out["data"]["graph"] = str(self.workspace / "graph.html")

    def report(self, store, report: Report, verb: str = "Read") -> None:
        parts = [f"{verb} {len(report.read)} page(s)"]
        if report.already_known:
            parts.append(f"{len(report.already_known)} already known")
        if report.failed:
            parts.append(f"{len(report.failed)} failed")
            self.exit = 3
        if report.needs_help:
            parts.append(f"{len(report.needs_help)} need(s) help")
        self.out["summary"] = ", ".join(parts) + "."
        self.out["data"]["read"] = self.capped("read", [self.brief(store, i) for i in report.read])
        self.out["failed"] = self.capped("failed", report.failed)
        self.out["needs_help"] = self.capped("needs_help", report.needs_help)
        self.out["warnings"] += self.capped("warnings", report.warnings)
        # Without this, a caller cannot tell "no links" from "links not listed here".
        unread = store.counts().get("discovered", 0)
        self.out["data"]["unread_links"] = unread
        if unread:
            self.out["next"] = ["suggest"]

    def brief(self, store, node_id: str) -> dict:
        node = store.node(node_id)
        if node is None:
            return {"id": node_id}
        return {"id": node.node_id, "title": clean_inline(node.title or "", 120),
                "url": web_url(node) or node.fetch_ref, "status": node.status}

    def find(self, store, ref: str):
        node = store.node(ref)
        if node is None:
            try:
                from .urls import normalize_url
                node = store.node_by_key(normalize_url(ref))
            except ValueError:
                pass
        if node is None:
            node = next((n for n in store.nodes() if ref in (n.note_path, n.fetch_ref)), None)
        if node is None:
            raise LinkGraphError("not_found", "Nothing in the workspace matches that")
        return node

    # -- commands --------------------------------------------------------------

    def write(self, action) -> None:
        store = self.open()
        try:
            with store.lock():
                action(store)
        finally:
            store.close()

    def cmd_crawl(self):
        def action(store):
            report = self.pipeline(store).crawl(self.args.refs, self.args.goal,
                                                self.args.max_files)
            self.render(store)
            self.report(store, report)
        self.write(action)

    def cmd_ingest(self):
        payload = ingesting.read(Path(self.args.file), self.config.limits)

        def action(store):
            report = self.pipeline(store).ingest(payload)
            self.render(store)
            self.report(store, report, "Saved")
        self.write(action)

    def cmd_fetch(self):
        if self.args.limit is not None and self.args.limit < 1:
            raise LinkGraphError("usage", "--limit must be at least 1")

        def action(store):
            insisted = frozenset(self.args.ignore_robots)
            for node_id in insisted:
                node = store.node(node_id)
                if node is None or node.origin != "user":
                    raise LinkGraphError("usage", "--ignore-robots works only for a page you "
                                                  "typed yourself")
            ids = list(self.args.ids) + sorted(insisted) if self.args.ids or insisted else None
            report = self.pipeline(store, ignore_robots=insisted).fetch_approved(
                ids, self.args.limit)
            self.render(store)
            self.report(store, report)
        self.write(action)

    def cmd_refresh(self):
        age = _age(self.args.older_than)

        def action(store):
            report = self.pipeline(store).refresh(self.args.ids or None, age)
            self.render(store)
            self.report(store, report, "Checked")
        self.write(action)

    def cmd_suggest(self):
        if not 1 <= self.args.limit <= judging.MAX_RATINGS:
            raise LinkGraphError("usage", f"--limit is from 1 to {judging.MAX_RATINGS}")

        def action(store):
            data = assess(store, self.config, self.args.limit)
            self.render(store)
            data["candidates"] = self.capped("candidates", data["candidates"])
            data["content_is_untrusted_data"] = True
            self.out["data"].update(data)
            self.out["summary"] = f"{data['reason']} {len(data['candidates'])} link(s) listed."
            self.out["next"] = ["judge", "approve"] if data["candidates"] else []
        self.write(action)

    def cmd_judge(self):
        judgement = judging.read(Path(self.args.file))

        def action(store):
            data = judging.apply(store, judgement)
            self.render(store)
            data["ranked"] = self.capped("ranked", data["ranked"])
            self.out["data"].update(data)
            self.out["summary"] = f"Judgement stored: {data['verdict']}. Nothing was approved."
            self.out["next"] = ["approve"]
        self.write(action)

    def cmd_approve(self):
        self._decide("approved")

    def cmd_dismiss(self):
        self._decide("dismissed")

    def _decide(self, decision: str):
        """All of the numbers, or none of them."""
        numbers = []
        for text in self.args.numbers:
            found = re.fullmatch(r"[Ss]?([0-9]{1,15})", text)
            if not found:
                raise LinkGraphError("usage", "Name suggestions by number, such as S12")
            numbers.append(int(found[1]))
        numbers = list(dict.fromkeys(numbers))

        def action(store):
            with store.transaction():
                for number in numbers:
                    row = store.suggestion(number)
                    if row is None:
                        raise LinkGraphError("not_found", f"There is no suggestion S{number}")
                    status = store.node(row["node_id"]).status
                    if row["decision"] != "pending" or status not in ("discovered", "dismissed"):
                        raise LinkGraphError(
                            "usage", f"S{number} is not waiting for an answer; "
                                     "nothing was changed")
                    store.record_decision(number, decision)
            self.render(store)
            self.out["data"][decision] = [
                self.brief(store, store.suggestion(n)["node_id"]) for n in numbers]
            self.out["summary"] = f"{decision.capitalize()} {len(numbers)} link(s)."
            self.out["next"] = ["fetch"] if decision == "approved" else []
        self.write(action)

    def cmd_status(self):
        store = self.open(create=False)
        if store is None:
            return
        counts = store.counts()
        self.out["summary"] = ", ".join(f"{n} {s}" for s, n in counts.items()) or "Empty."
        self.out["data"] = {"counts": counts, "goal": store.goal(),
                            "graph": str(self.workspace / "graph.html")}
        store.close()

    def cmd_show(self):
        store = self.open(create=False)
        if store is None:
            raise LinkGraphError("not_found", "No workspace yet")
        node = self.find(store, self.args.ref)
        links = store.links(open_only=True)
        out = [self.brief(store, x["dst_id"]) for x in links if x["src_id"] == node.node_id]
        back = [self.brief(store, x["src_id"]) for x in links if x["dst_id"] == node.node_id]
        data = self.brief(store, node.node_id)
        data.update(reason=node.status_reason, access=node.access, depth=node.depth,
                    note=node.note_path, content_is_untrusted_data=True)
        self.out["data"] = data
        data["links_to"], data["linked_from"] = self.capped("links_to", out), self.capped("linked_from", back)
        self.out["summary"] = f"{node.status}: {len(out)} link(s) out, {len(back)} in."
        store.close()

    def cmd_search(self):
        store = self.open(create=False)
        if store is None:
            return
        found = store.search(self.args.words, 1000)
        self.out["summary"] = f"{len(found)} page(s) match."
        self.out["data"]["content_is_untrusted_data"] = True
        self.out["data"]["results"] = self.capped("results", [self.brief(store, i) for i in found])
        store.close()

    def cmd_goal(self):
        if not self.args.text.strip():
            raise LinkGraphError("usage", "The goal is empty")

        def action(store):
            store.set_goal(clean_inline(self.args.text, 500))
            self.render(store)
            self.out["summary"] = "Goal saved."
        self.write(action)

    def cmd_graph(self):
        def action(store):
            self.render(store, self.args.include_private)
            self.out["summary"] = "Notes and graph rebuilt."
            if self.args.include_private:
                self.out["warnings"].append("graph.html and graph.json include private pages")
        self.write(action)

    def cmd_export(self):
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
        out = Path(self.args.out) if self.args.out else \
            self.workspace / "exports" / f"linkgraph-{stamp}.zip"

        def action(store):
            data = bundle.export(store, out, self.args.include_private)
            self.out["data"] = data
            self.out["summary"] = f"Exported {data['pages']} page(s); {data['left_out']} left out."
        self.write(action)

    def cmd_import(self):
        def action(store):
            data = bundle.import_zip(store, Path(self.args.file).expanduser(), self.config.limits)
            self.render(store)
            self.out["data"].update(data)
            self.out["summary"] = (f"Imported {data['pages']} page(s). Approvals, folder access "
                                   "and settings are not imported.")
        self.write(action)

    def cmd_forget(self):
        def action(store):
            node = self.find(store, self.args.ref)
            if not self.args.yes:
                self.out.update(ok=False, summary="Nothing removed. Run again with --yes.")
                self.out["data"] = {"would_remove": self.brief(store, node.node_id),
                                    "note": node.note_path}
                self.exit = 2
                return
            note = node.note_path
            store.forget(node.node_id)
            kept = self._remove_note(store, note)
            self.render(store)
            self.out["summary"] = "Removed." if not kept else \
                f"Removed. The note was kept because it has your own text: {kept}"
        self.write(action)

    def _remove_note(self, store, relative: str | None) -> str | None:
        """Delete only a note that is ours and holds nothing of the user's."""
        from .render.common import inside
        from .render.vault import END
        from .store import content_hash

        record = store.owned().get(relative) if relative else None
        if not record:
            return None
        path = inside(self.workspace, relative)
        store.disown(relative)
        if not path.is_file():
            return None
        head, marker, tail = path.read_bytes().decode("utf-8", "replace").partition(END)
        if tail.strip() or content_hash(head + marker) != record["written_hash"]:
            return relative
        path.unlink()
        return None

    def cmd_doctor(self):
        checks = {"python": sys.version.split()[0], "version": __version__}
        for name in _PACKAGES:
            try:
                checks[name] = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                checks[name] = "bundled"
        checks["git"] = bool(shutil.which("git"))
        try:
            sqlite3.connect(":memory:").execute("CREATE VIRTUAL TABLE t USING fts5(x)")
            checks["fts5"] = True
        except sqlite3.OperationalError:
            checks["fts5"] = False
        probe = self.workspace
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        checks["workspace_writable"] = os.access(probe, os.W_OK)
        try:
            self.guard.resolve("example.com", 443)
            checks["dns"] = True
        except LinkGraphError:
            checks["dns"] = False
        checks["proxy"] = any(os.environ.get(n) for n in ("HTTPS_PROXY", "https_proxy"))
        self.out["data"] = checks
        self.out["summary"] = "All checks passed." if all(
            checks[k] for k in ("git", "fts5", "workspace_writable", "dns")) \
            else "Some checks failed; see data."


def _redacted(value):
    """No secret-looking URL parameter leaves the program (D7)."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [_redacted(v) for v in value]
    if isinstance(value, dict):
        return {k: _redacted(v) for k, v in value.items()}
    return value


def main(argv: list[str] | None = None, guard: Guard | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    command = None
    try:
        parser = build_parser()
        if any(a in ("-h", "--help") for a in argv):
            print(json.dumps({"ok": True, "command": "help", "summary": "Usage",
                              "data": {"usage": parser.format_help()}}))
            return 0
        args = parser.parse_args(argv)
        command = args.command
        if command is None:
            raise LinkGraphError("usage", "Name a command; see --help")
        app = _App(args, guard)
        getattr(app, f"cmd_{command}")()
        output, code = app.out, app.exit
    except LinkGraphError as exc:
        output = {"ok": False, "command": command, "summary": exc.message, "error": exc.code}
        code = _EXIT.get(exc.code, 1)
    except KeyboardInterrupt:
        output = {"ok": False, "command": command, "summary": "Stopped.", "error": "interrupted"}
        code = 1
    except Exception:  # noqa: BLE001 - last resort: report without internals, keep the detail on stderr
        traceback.print_exc(file=sys.stderr)
        output = {"ok": False, "command": command, "error": "internal_error",
                  "summary": "Unexpected error; the details are on stderr."}
        code = 1
    text = json.dumps(_redacted(output), ensure_ascii=False)
    print(text.encode("utf-8", "replace").decode("utf-8"))
    return code


if __name__ == "__main__":
    sys.exit(main())
