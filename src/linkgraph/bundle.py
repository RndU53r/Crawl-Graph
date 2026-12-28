"""Move a workspace as a ZIP. An imported ZIP is untrusted: it brings pages and links only."""
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import urls
from .errors import LinkGraphError
from .model import Document, Fetched, FoundLink, Limits, RenderOptions
from .render import render_all
from .render.common import hidden_nodes, redact_text
from .sanitize import clean_inline, safe_markdown
from .store import SCHEMA_VERSION, Store, Target, utcnow

MAX_ENTRIES = 20_000
MAX_UNPACKED = 1024 * 1024 * 1024
_DB = ".linkgraph/graph.db"
_OLDEST = "1970-01-01T00:00:00Z"
_POSITIONS = {"body", "list", "nav", "aside", "footer", "data"}
_KINDS = {"page", "pdf", "json", "file", "repo", "other"}
_VIAS = {"http", "file", "git", "ingest", "browser"}
_LINK_TARGET = re.compile(r"\]\([^)\n]*\)")          # addresses do not count as page words


# -- export --------------------------------------------------------------------

def export(store: Store, out: Path, include_private: bool = False) -> dict:
    """Write a ZIP built from a **new** database, so left-out text is not hiding in it."""
    out = out.expanduser()
    if out.exists() or out.is_symlink():
        raise LinkGraphError("file_exists", "That file exists; export never overwrites")
    nodes = store.nodes()
    hidden = hidden_nodes(store, nodes, include_private)
    with tempfile.TemporaryDirectory(dir=store.path.parent) as temporary:
        stage = Path(temporary)
        copy = Store.open(stage)
        try:
            count = _copy(store, copy, [n for n in nodes if n.node_id not in hidden])
            render_all(copy, stage, RenderOptions(include_private=include_private))
        finally:
            copy.close()
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            handle = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as exc:
            raise LinkGraphError("file_exists", "That file exists; export never overwrites") \
                from exc
        with os.fdopen(handle, "wb") as raw, zipfile.ZipFile(raw, "w",
                                                             zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(stage.rglob("*")):
                relative = path.relative_to(stage).as_posix()
                if path.is_file() and (relative == _DB or not relative.startswith(".linkgraph/")):
                    archive.write(path, relative)
    return {"path": str(out.resolve()), "pages": count, "left_out": len(hidden)}


def _redacted_snapshot(snapshot: dict | None) -> dict | None:
    if snapshot is None:
        return None
    return snapshot | {"body_markdown": redact_text(snapshot["body_markdown"])}


def _copy(source: Store, copy: Store, nodes: list) -> int:
    """Copy allowed nodes and their current text, redacting as we go."""
    snapshots = source.current_snapshots()
    sources = {s["source_id"]: s for s in source.sources()}
    by_id, records = {}, []
    for node in nodes:
        origin = sources[node.source_id]
        local = origin["kind"] != "web"
        root = origin["root_ref"]
        name = root.rstrip("/").rsplit("/", 1)[-1] if origin["kind"] == "folder" \
            else urls.redact_url(root)                 # never the path on this computer
        key = node.node_key if node.node_key.startswith("file:") else urls.redact_url(node.node_key)
        records.append({
            "key": key, "kind": node.kind, "ref": urls.redact_url(node.fetch_ref),
            "source_kind": origin["kind"], "source_root": name if local else urls.redact_url(root),
            "source_id": node.source_id, "access": node.access, "depth": node.depth,
            "title": redact_text(node.title or ""),
            "snapshot": _redacted_snapshot(snapshots.get(node.node_id))})
        by_id[node.node_id] = records[-1]
    links: dict[str, list] = {}
    for link in source.links(open_only=True):
        if link["src_id"] in by_id and link["dst_id"] in by_id:
            links.setdefault(link["src_id"], []).append((by_id[link["dst_id"]], {
                **link, "anchor": redact_text(link["anchor"]),
                "context": redact_text(link["context"]),
                "section": redact_text(link["section"])}))
    goal = source.goal()
    if goal:
        copy.set_goal(redact_text(goal))
    outgoing = {by_id[k]["key"]: v for k, v in links.items()}
    return _load(copy, records, outgoing)


# -- import --------------------------------------------------------------------

def _check_entries(archive: zipfile.ZipFile) -> None:
    entries = archive.infolist()
    if len(entries) > MAX_ENTRIES:
        raise LinkGraphError("unsafe_zip", "The ZIP holds too many files")
    total = 0
    for entry in entries:
        name = entry.filename
        path = PurePosixPath(name)
        if "\\" in name or path.is_absolute() or ".." in path.parts or ":" in name.split("/")[0]:
            raise LinkGraphError("unsafe_zip", "The ZIP holds a path that leaves its folder")
        if stat.S_ISLNK(entry.external_attr >> 16):
            raise LinkGraphError("unsafe_zip", "The ZIP holds a link")
        total += entry.file_size
    if total > MAX_UNPACKED:
        raise LinkGraphError("unsafe_zip", "The ZIP unpacks to more than 1 GB")


def import_zip(store: Store, path: Path, limits: Limits) -> dict:
    """Merge pages and links. Approvals, origins, local paths, settings and caches are ignored."""
    try:
        with zipfile.ZipFile(path) as archive, \
                tempfile.TemporaryDirectory(dir=store.path.parent) as temporary:
            _check_entries(archive)
            database = Path(temporary) / "incoming.db"
            with archive.open(_DB) as packed, open(database, "xb") as unpacked:
                shutil.copyfileobj(_Capped(packed, MAX_UNPACKED), unpacked)
            records, links, goal = _read(database, limits)
    except (zipfile.BadZipFile, KeyError, NotImplementedError, RuntimeError) as exc:
        raise LinkGraphError("unsafe_zip", "This is not a readable export") from exc
    except OSError as exc:
        raise LinkGraphError("not_found", "The ZIP cannot be read") from exc
    with store.transaction():
        merged = _load(store, records, links)
        if goal and not store.goal():
            store.set_goal(goal)
    return {"pages": merged, "seen": len(records)}


class _Capped:
    """Stop if a file unpacks to more than its header promised."""

    def __init__(self, stream, limit: int):
        self.stream, self.left = stream, limit

    def read(self, size: int = -1) -> bytes:
        data = self.stream.read(min(size if size > 0 else 65536, 65536))
        self.left -= len(data)
        if self.left < 0:
            raise LinkGraphError("unsafe_zip", "The ZIP unpacks to more than 1 GB")
        return data


def _text(value, limit: int = 2000) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _stamp(value) -> str:
    """A real time that has passed. Anything else counts as oldest, so it replaces nothing."""
    text = _text(value, 20)
    try:
        datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return _OLDEST
    return text if text <= utcnow() else _OLDEST


def _identity(row: dict, source: dict) -> tuple[str, str, str, str] | None:
    """(key, source kind, source root, fetch ref), recomputed rather than believed."""
    key, ref = _text(row["node_key"]), _text(row["fetch_ref"])
    if source["kind"] in ("folder", "repo"):
        name = clean_inline(_text(source["root_ref"]).rstrip("/").rsplit("/", 1)[-1], 80)
        root = f"imported:{name.removeprefix('imported:') or 'files'}"
        if key.startswith("file:"):
            relative = key.split("/", 1)[1] if "/" in key else ""
            if not relative or ".." in PurePosixPath(relative).parts:
                return None
            return urls.file_key(urls.source_id(source["kind"], root), relative), \
                source["kind"], root, relative
        return f"{source['kind']}:{urls.source_id(source['kind'], root)}", source["kind"], root, "."
    try:
        key = urls.normalize_url(key)
        if urls.normalize_url(ref) != key:
            ref = key
    except ValueError:
        return None
    return key, "web", urls.origin_of(key), ref


def _read(database: Path, limits: Limits):
    """Validate every value from an imported database; nothing in it is trusted."""
    connection = sqlite3.connect(f"file:{database}?mode=ro&immutable=1", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA trusted_schema=OFF")
        Store.check_schema(connection)
        version = connection.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
        if int(version[0]) != SCHEMA_VERSION:
            raise LinkGraphError("unsafe_zip", "The export is from a different version")
        sources = {r["source_id"]: dict(r) for r in connection.execute("SELECT * FROM sources")}
        records, by_id = [], {}
        for row in connection.execute("SELECT * FROM nodes ORDER BY node_id"):
            row = dict(row)
            identity = _identity(row, sources[row["source_id"]])
            if identity is None:
                continue
            key, source_kind, root, ref = identity
            snapshot = connection.execute("SELECT * FROM snapshots WHERE snapshot_id=?",
                                          (row["current_snapshot_id"],)).fetchone()
            if snapshot is not None:
                snapshot = dict(snapshot)
                body = _text(snapshot["body_markdown"], limits.max_text_bytes)
                snapshot = {
                    "body_markdown": safe_markdown(body), "fetched_at": _stamp(snapshot["fetched_at"]),
                    "via": snapshot["via"] if snapshot["via"] in _VIAS else "ingest",
                    "mime": clean_inline(_text(snapshot["mime"]), 80),
                    "complete": bool(snapshot["complete"])}
            record = {
                "key": key, "source_kind": source_kind, "source_root": root, "ref": ref,
                "source_id": urls.source_id(source_kind, root),
                "kind": row["kind"] if row["kind"] in _KINDS else "other",
                "access": "public" if row["access"] == "public" else "private",
                "depth": row["depth"] if isinstance(row["depth"], int) else 1,
                "title": clean_inline(_text(row["title"]), 300), "snapshot": snapshot}
            records.append(record)
            by_id[row["node_id"]] = record
        links: dict[str, list] = {}
        for row in connection.execute("SELECT * FROM links WHERE closed_at IS NULL "
                                      "ORDER BY link_id"):
            source_record, target = by_id.get(row["src_id"]), by_id.get(row["dst_id"])
            if source_record and target:
                links.setdefault(source_record["key"], []).append((target, {
                    "kind": "contains" if row["kind"] == "contains" else "links_to",
                    "anchor": clean_inline(_text(row["anchor"])),
                    "section": clean_inline(_text(row["section"])),
                    "context": clean_inline(_text(row["context"]), 300),
                    "locator": clean_inline(_text(row["locator"])),
                    "position": row["position"] if row["position"] in _POSITIONS else "body",
                    "nofollow": bool(row["nofollow"])}))
        goal = connection.execute("SELECT text FROM goals WHERE active=1").fetchone()
        return records, links, clean_inline(_text(goal[0]), 500) if goal else None
    except (sqlite3.DatabaseError, KeyError, TypeError, ValueError, IndexError) as exc:
        raise LinkGraphError("unsafe_zip", "The database in this export is damaged") from exc
    finally:
        connection.close()


def _load(store: Store, records: list[dict], links: dict[str, list]) -> int:
    """Merge records into a store by key; the newer snapshot wins. Grants no permission."""
    merged = 0
    with store.transaction():
        ids = {}
        for record in records:
            existing = store.node_by_key(record["key"])
            store.ensure_source(record["source_kind"], record["source_root"])
            source = urls.source_id(record["source_kind"], record["source_root"])
            if existing is None and record["source_kind"] != "web":
                store.set_source(source, config={"inactive": True})
            node = store.ensure_node(
                record["key"], source, record["kind"], record["ref"], origin="link",
                status="discovered", depth=record["depth"], access=record["access"])
            ids[record["key"]] = node
        for record in records:
            snapshot, node = record["snapshot"], ids[record["key"]]
            if snapshot is None:
                continue
            local = store.snapshot(node.node_id)
            if local and local["fetched_at"] >= snapshot["fetched_at"]:
                continue
            targets = []
            for target, link in links.get(record["key"], []):
                targets.append(Target(
                    target["key"], urls.source_id(target["source_kind"], target["source_root"]),
                    target["source_kind"], target["source_root"], target["kind"], target["ref"],
                    FoundLink(target["ref"], link["anchor"], link["section"], link["context"],
                              link["locator"], link["position"], bool(link["nofollow"])),
                    link["kind"]))
            body = snapshot["body_markdown"]
            store.save_page(
                node.node_id,
                Fetched(record["ref"], record["ref"], mime=snapshot["mime"] or "text/markdown",
                        via=snapshot["via"]),
                Document(title=record["title"], markdown=body,
                         body_without_links=_LINK_TARGET.sub("]", body)),
                targets, complete=bool(snapshot["complete"]), at=snapshot["fetched_at"])
            merged += 1
    return merged
