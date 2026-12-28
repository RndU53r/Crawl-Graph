"""Crawl, fetch approved pages, refresh. One commit per page; only the main thread writes."""
import json
import posixpath
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import registry, urls, worker
from .config import Config
from .errors import LinkGraphError, status_for
from .fetchers import folder as folders
from .fetchers import repo as repos
from .fetchers.ingest import IngestFetcher, Payload
from .model import Document, Fetched, FoundLink, Node, SourceRef
from .net.client import Client
from .net.guard import Guard
from .net.robots import HostPacer, Robots
from .sanitize import escape_label, safe_markdown
from .store import Store, Target, content_hash

LOGIN_WORDS = 150
EMPTY_WORDS = 30
_HELP = {"http_401": "login", "login_redirect": "login", "login_form": "login",
         "network_blocked": "network"}


@dataclass
class Report:
    read: list[str] = field(default_factory=list)            # node ids
    already_known: list[str] = field(default_factory=list)
    failed: list[dict] = field(default_factory=list)
    needs_help: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


class Pipeline:
    def __init__(self, store: Store, config: Config, workspace: Path, guard: Guard | None = None,
                 sleep=time.sleep, ignore_robots: frozenset[str] = frozenset()):
        self.store = store
        self.limits = config.limits
        self.workspace = workspace.resolve()
        self.guard = guard or Guard()
        self.client = Client(self.limits, self.guard, sleep=sleep)
        self.robots = Robots(self.client, store.hosts())
        self.web = registry.create("fetcher", "web", self.client, self.robots, HostPacer(sleep),
                                   ignore_robots)
        self.repo = registry.create("fetcher", "repo", self.workspace / ".linkgraph" / "cache",
                                    self.guard)
        self.policy = registry.create("policy", "suggest_only", store)

    # -- commands --------------------------------------------------------------

    def crawl(self, inputs: list[str], goal: str | None = None,
              max_files: int | None = None) -> Report:
        report = Report()
        if max_files is not None:
            self.limits = replace(self.limits, max_files=max_files)
        if goal:
            self.store.set_goal(goal)
        chosen = []
        for raw in inputs:
            try:
                node = self._register(raw)
            except LinkGraphError as exc:
                report.failed.append({"id": None, "url": urls.redact_url(raw), "code": exc.code,
                                      "message": exc.message})
                continue
            if node.status == "fetched":
                report.already_known.append(node.node_id)
            else:
                chosen.append(node.node_id)
        if chosen:
            self._run([self.store.node(i) for i in dict.fromkeys(chosen)], report)
        return report

    def fetch_approved(self, ids: list[str] | None = None, limit: int | None = None) -> Report:
        report = Report()
        self.store.release_expired_leases()
        if ids is None:
            nodes = self.store.approved(limit or self.limits.fetch_limit)
        else:
            nodes = []
            for node_id in dict.fromkeys(ids):
                node = self.store.node(node_id)
                if node is None:
                    report.failed.append({"id": node_id, "url": "", "code": "not_found"})
                elif node.status == "fetched":
                    report.already_known.append(node_id)
                elif node.status not in ("approved", "failed", "blocked", "needs_login"):
                    report.failed.append(self._entry(node, "not_approved"))
                else:
                    nodes.append(node)
        self._run(nodes, report)
        return report

    def refresh(self, ids: list[str] | None = None, older_than: timedelta | None = None) -> Report:
        report = Report()
        self.store.release_expired_leases()
        snapshots = self.store.current_snapshots()
        cutoff = None
        if older_than is not None:
            cutoff = (datetime.now(UTC) - older_than).strftime("%Y-%m-%dT%H:%M:%SZ")
        due = []
        for node in self.store.nodes("fetched"):
            snapshot = snapshots.get(node.node_id)
            source = self.store.source(node.source_id)
            if (ids is not None and node.node_id not in ids) or snapshot is None:
                continue
            if cutoff and snapshot["last_checked_at"] > cutoff:
                continue
            if snapshot["via"] in ("ingest", "browser"):
                report.needs_help.append(self._entry(node, "ingested", "browser"))
                continue
            if node.origin == "container" and source["kind"] in ("folder", "repo"):
                continue                               # reread with its container
            due.append(node)
        self._run(due, report, refreshing=True)
        return report

    def ingest(self, payload: Payload) -> Report:
        report = Report()
        origin = urls.origin_of(payload.key)
        with self.store.transaction():
            source = self.store.ensure_source("web", origin)
            # A new node gets origin 'link': ingesting content must not permit fetching it.
            node = self.store.ensure_node(payload.key, source, "page", payload.url, origin="link",
                                          status="discovered", access=payload.access)
        fetched = IngestFetcher(payload).fetch(None, self.limits)
        document = worker.extract(fetched, self.limits)
        document = replace(
            document, title=payload.title or document.title,
            links=(document.links + payload.links)[:self.limits.max_links_per_page],
            links_complete=payload.links_complete and document.links_complete)
        self._commit(node, fetched, document, report)
        return report

    # -- inputs ----------------------------------------------------------------

    def _register(self, raw: str) -> Node:
        """Create or find the node for something the user named, and mark it approved."""
        if raw.lower().startswith(("http://", "https://")):
            repository = repos.parse_repo_url(raw)
            if repository:
                clone, branch = repository
                return self._user_node("repo", clone, "repo:" + clone.removesuffix(".git"),
                                       "repo", clone, {"branch": branch})
            try:
                key = urls.normalize_url(raw)
            except ValueError as exc:
                raise LinkGraphError("usage", f"Not a usable URL: {exc}") from exc
            return self._user_node("web", urls.origin_of(key), key, _kind_of(key), raw.strip(), None)
        if "://" in raw:
            raise LinkGraphError("usage", "Only http, https and local paths are read")
        path = Path(raw).expanduser()
        if path.is_file():
            resolved = path.resolve()
            if folders.secret_name(resolved.as_posix()):
                raise LinkGraphError("secret_file", "Files that usually hold secrets are not read")
            source = urls.source_id("folder", str(resolved.parent))
            return self._user_node("folder", str(resolved.parent),
                                   urls.file_key(source, resolved.name), "file", resolved.name,
                                   None)
        root = folders.check_root(path)
        if root.is_relative_to(self.workspace):
            raise LinkGraphError("outside_root", "The workspace itself is not read")
        source = urls.source_id("folder", str(root))
        return self._user_node("folder", str(root), f"folder:{source}", "other", ".", None)

    def _user_node(self, source_kind, root_ref, key, node_kind, fetch_ref, config) -> Node:
        with self.store.transaction():
            source = self.store.ensure_source(source_kind, root_ref)
            if config is not None:
                self.store.set_source(source, config=config)
            node = self.store.ensure_node(key, source, node_kind, fetch_ref, origin="user",
                                          status="approved")
            self.store.update_node(node.node_id, origin="user", depth=0)
            if node.status not in ("fetched", "fetching"):
                self.store.set_status(node.node_id, "approved")
        return self.store.node(node.node_id)

    # -- running ---------------------------------------------------------------

    def _run(self, nodes: list[Node], report: Report, refreshing: bool = False) -> None:
        allowed = []
        for node in nodes:
            if self.policy.may_fetch(node):
                allowed.append(node)
            else:
                report.failed.append(self._entry(node, "not_approved"))
        pages = []
        for node in allowed:
            kind = self.store.source(node.source_id)["kind"]
            if node.node_key.startswith(("folder:", "repo:")):
                self._guarded(node, report, lambda n=node: self._container(n, report))
            elif kind in ("folder", "repo"):
                self._guarded(node, report, lambda n=node: self._file(n, report))
            else:
                pages.append(node)
        self._pages(pages, report, refreshing)

    def _pages(self, nodes: list[Node], report: Report, refreshing: bool) -> None:
        """Fetch in parallel, commit in queue order, so identical input gives identical ids."""
        jobs = []
        for node in nodes:
            snapshot = self.store.snapshot(node.node_id) if refreshing else None
            jobs.append(SourceRef(node.node_id, "web", node.fetch_ref,
                                  snapshot and snapshot["etag"],
                                  snapshot and snapshot["last_modified"]))
            self.store.mark_fetching(node.node_id)

        def work(job: SourceRef):
            try:
                fetched = self.web.fetch(job, self.limits)
                document = None if fetched.not_modified else worker.extract(fetched, self.limits)
                return fetched, document
            except LinkGraphError as exc:
                return exc

        try:
            with ThreadPoolExecutor(max_workers=self.limits.workers) as pool:
                for node, result in zip(nodes, pool.map(work, jobs), strict=True):
                    current = self.store.node(node.node_id)
                    if current is None:              # merged away by an earlier redirect
                        continue
                    if isinstance(result, LinkGraphError):
                        self._fail(current, result, report)
                    elif result[0].not_modified:
                        self.store.touch(current.node_id)
                        report.read.append(current.node_id)
                    else:
                        self._commit(current, *result, report)
        finally:
            for origin, row in sorted(self.robots.changed.items()):
                self.store.save_host(origin, *row)

    def _guarded(self, node: Node, report: Report, action) -> None:
        try:
            action()
        except LinkGraphError as exc:
            self._fail(self.store.node(node.node_id), exc, report)

    def _fail(self, node: Node, error: LinkGraphError, report: Report) -> None:
        # A page that was read before stays read: a failed refresh changes nothing.
        status = "fetched" if node.current_snapshot_id else status_for(error.code)
        self.store.set_status(node.node_id, status, error.code)
        entry = self._entry(node, error.code, _HELP.get(error.code))
        entry["message"] = error.message
        report.failed.append(entry)
        if error.code in _HELP:
            report.needs_help.append(self._entry(node, error.code, _HELP[error.code]))

    def _entry(self, node: Node, code: str, help_with: str | None = None) -> dict:
        ref = node.fetch_ref
        if node.node_key.startswith("folder:"):
            ref = self.store.source(node.source_id)["root_ref"]
        entry = {"id": node.node_id, "url": urls.redact_url(ref), "code": code}
        if help_with:
            entry["help"] = help_with
        return entry

    # -- folders and repositories ----------------------------------------------

    def _container(self, node: Node, report: Report) -> None:
        source = self.store.source(node.source_id)
        if source["kind"] == "folder":
            root = folders.check_root(Path(source["root_ref"]))
            listing = folders.list_files(root, exclude=self.workspace)
            if len(listing.files) > self.limits.max_files:
                self._ask_to_confirm(node, listing, report)
                return
            title, languages = root.name, {}
        else:
            config = json.loads(source["config_json"])
            root, commit, branch, tracked = self.repo.clone(
                source["root_ref"], config.get("branch"), source["source_id"], self.limits)
            if commit == source["version_ref"] and node.current_snapshot_id:
                self.store.set_status(node.node_id, "fetched")
                report.already_known.append(node.node_id)
                return
            listing = folders.list_files(root, only=tracked)
            listing.files = [f for f in listing.files
                             if Path(f).suffix.lower() in repos.DOC_SUFFIXES]
            listing.files = listing.files[:self.limits.max_files]
            title = source["root_ref"].removesuffix(".git").rsplit("/", 1)[-1]
            languages = {}
            for path in tracked:
                name = repos.LANGUAGES.get(Path(path).suffix.lower())
                if name:
                    languages[name] = languages.get(name, 0) + 1
            self.store.set_source(source["source_id"], version_ref=commit,
                                  config=config | {"branch": config.get("branch"),
                                                   "checked_out": branch})
        self._save_container(node, source, listing, title, languages, report)
        for node_id in self.store.files_of(source["source_id"]).values():
            child = self.store.node(node_id)
            if child.fetch_ref in set(listing.files) and self.policy.may_fetch(child):
                self._guarded(child, report, lambda c=child, r=root: self._file(c, report, r))

    def _save_container(self, node, source, listing, title, languages, report) -> None:
        lines = [f"{len(listing.files)} file(s) read."]
        lines += [f"- {name}: {count} code file(s)" for name, count in sorted(languages.items())]
        lines += [f"- not read, {ext}: {count}" for ext, count in sorted(listing.other.items())]
        lines += [f"- skipped ({reason}): {escape_label(path)}"
                  for path, reason in listing.skipped[:100]]
        markdown = safe_markdown("\n".join(lines))
        targets = []
        for rel in listing.files:
            kind = {".pdf": "pdf", ".json": "json"}.get(Path(rel).suffix.lower(), "file")
            targets.append(Target(
                urls.file_key(source["source_id"], rel), source["source_id"], source["kind"],
                source["root_ref"], kind, rel, FoundLink(rel, anchor=rel, position="list"),
                "contains"))
        with self.store.transaction():
            self.store.save_page(
                node.node_id, Fetched(node.node_key, node.node_key, via=_via(source["kind"])),
                Document(title=title, markdown=markdown), targets, complete=True)
            config = json.loads(self.store.source(source["source_id"])["config_json"])
            for rel, node_id in self.store.files_of(source["source_id"]).items():
                if rel not in set(listing.files):
                    continue
                if source["kind"] == "repo":
                    address = repos.blob_url(source["root_ref"], config["checked_out"], rel)
                    if address:
                        self.store.add_alias(urls.normalize_url(address), node_id, "repo_blob")
                child = self.store.node(node_id)
                if child.status == "discovered":
                    self.store.set_status(node_id, "approved")
        report.read.append(node.node_id)

    def _ask_to_confirm(self, node, listing, report) -> None:
        sizes: dict[str, int] = {}
        for rel in listing.files:
            top = rel.split("/")[0] if "/" in rel else "."
            sizes[top] = sizes.get(top, 0) + 1
        largest = sorted(sizes.items(), key=lambda x: (-x[1], x[0]))[:5]
        entry = self._entry(node, "needs_confirmation", "confirm")
        entry["files"] = len(listing.files)
        entry["largest"] = [{"folder": name, "files": count} for name, count in largest]
        report.needs_help.append(entry)
        self.store.set_status(node.node_id, "approved")

    def _root_of(self, source: dict) -> Path:
        if source["kind"] == "folder":
            return Path(source["root_ref"])
        clone = self.workspace / ".linkgraph" / "cache" / source["source_id"]
        if not clone.is_dir():
            config = json.loads(source["config_json"])
            self.repo.clone(source["root_ref"], config.get("branch"), source["source_id"],
                            self.limits)
        return clone.resolve()

    def _file(self, node: Node, report: Report, root: Path | None = None) -> None:
        source = self.store.source(node.source_id)
        root = root or self._root_of(source)
        fetcher = registry.create("fetcher", "folder", root, source["source_id"])
        self.store.mark_fetching(node.node_id)
        fetched = fetcher.fetch(SourceRef(node.node_id, "folder", node.fetch_ref), self.limits)
        fetched = replace(fetched, via=_via(source["kind"]))
        self._commit(node, fetched, worker.extract(fetched, self.limits), report)

    # -- saving ----------------------------------------------------------------

    def _commit(self, node: Node, fetched: Fetched, document: Document, report: Report) -> None:
        warnings = list(fetched.warnings) + list(document.warnings)
        words = len(document.markdown.split())
        if fetched.via == "http":
            if "password_field" in warnings and words < LOGIN_WORDS:
                self._fail(node, LinkGraphError("login_form", "The page asks for a sign-in"),
                           report)
                return
            if words < EMPTY_WORDS and "has_script" in warnings:
                warnings.append("needs_browser")
        warnings = [w for w in warnings if w not in ("has_script", "password_field")]
        with self.store.transaction():
            node = self._resolve_identity(node, fetched, document)
            targets, unresolved = self._targets(node, document)
            if unresolved:
                warnings.append("unresolved_wikilink")
            digest = content_hash(document.markdown)
            twin = next((k for k, s in sorted(self.store.current_snapshots().items())
                         if s["content_hash"] == digest and k != node.node_id), None)
            if twin and document.markdown:
                warnings.append(f"same_content_as:{twin}")
            complete = not fetched.truncated and "needs_browser" not in warnings
            title = document.title or unquote(
                urlsplit(node.fetch_ref).path.rstrip("/").rsplit("/", 1)[-1]) \
                or urls.host_of(node.fetch_ref)
            self.store.save_page(node.node_id, fetched, replace(document, title=title), targets,
                                 complete=complete, warnings=tuple(sorted(set(warnings))))
            kind = {"application/pdf": "pdf", "application/json": "json"}.get(fetched.mime)
            if node.kind in ("page", "pdf", "json", "file"):
                base = "file" if fetched.via in ("file", "git") else "page"
                self.store.update_node(node.node_id, kind=kind or base)
        report.read.append(node.node_id)
        report.warnings.extend(f"{node.node_id}: {w}" for w in sorted(set(warnings)))
        if "needs_browser" in warnings:
            report.needs_help.append(self._entry(node, "needs_browser", "browser"))

    def _resolve_identity(self, node: Node, fetched: Fetched, document: Document) -> Node:
        """A redirect, then a same-host canonical link, may change which node this is."""
        if fetched.via != "http":
            return node
        node = self._become(node, fetched.final_ref, "redirect")
        if document.canonical:
            try:
                wanted = urlsplit(urls.normalize_url(document.canonical))
            except ValueError:
                return node
            key = wanted.geturl()
            # Never onto a page we already know: a page must not speak for another one.
            if _only_tidies(urlsplit(node.node_key), wanted) and not self.store.node_by_key(key):
                node = self._become(node, document.canonical, "canonical")
        return node

    def _become(self, node: Node, url: str, reason: str) -> Node:
        try:
            key = urls.normalize_url(url)
        except ValueError:
            return node
        if key == node.node_key:
            return node
        other = self.store.node_by_key(key)
        if other and other.node_id != node.node_id:
            self.store.merge_nodes(node.node_id, other.node_id, reason)
            return self.store.node(other.node_id)
        self.store.rekey(node.node_id, key, reason)
        if reason == "redirect":
            self.store.update_node(node.node_id, fetch_ref=url)
        return self.store.node(node.node_id)

    def _targets(self, node: Node, document: Document) -> tuple[list[Target], bool]:
        source = self.store.source(node.source_id)
        local = source["kind"] in ("folder", "repo")
        files = self.store.files_of(source["source_id"]) if local else {}
        targets, unresolved = [], False
        for link in document.links:
            url = link.url
            if url.lower().startswith(("http://", "https://")):
                try:
                    key = urls.normalize_url(url)
                except ValueError:
                    continue
                origin = urls.origin_of(key)
                targets.append(Target(key, urls.source_id("web", origin), "web", origin,
                                      _kind_of(key), url, link))
                continue
            if not local or not node.node_key.startswith("file:"):
                continue
            if url.startswith("wikilink:"):
                wanted = url.removeprefix("wikilink:").lower()
                found = [f for f in files if wanted in
                         (f.lower(), posixpath.basename(f).lower(),
                          posixpath.splitext(posixpath.basename(f))[0].lower(),
                          posixpath.splitext(f)[0].lower())]
                if len(found) != 1:
                    unresolved = True
                    continue
                rel = found[0]
            else:
                path = unquote(url.split("#")[0].split("?")[0])
                if not path or ":" in path.split("/")[0]:
                    continue
                base = "" if path.startswith("/") else posixpath.dirname(node.fetch_ref)
                rel = posixpath.normpath(posixpath.join(base, path.lstrip("/")))
                if rel not in files:
                    continue
            targets.append(Target(urls.file_key(source["source_id"], rel), source["source_id"],
                                  source["kind"], source["root_ref"], "file", rel, link))
        return targets, unresolved


def _only_tidies(here, wanted) -> bool:
    """A canonical address may drop parameters, a trailing slash or index.html, nothing else."""
    def path(split):
        return re.sub(r"/(index\.html?)?$", "", split.path)

    return (here.scheme, here.netloc, path(here)) == (wanted.scheme, wanted.netloc, path(wanted)) \
        and set(wanted.query.split("&")) - {""} <= set(here.query.split("&"))


def _kind_of(key: str) -> str:
    path = urlsplit(key).path.lower()
    return "pdf" if path.endswith(".pdf") else "json" if path.endswith(".json") else "page"


def _via(source_kind: str) -> str:
    return "git" if source_kind == "repo" else "file"
