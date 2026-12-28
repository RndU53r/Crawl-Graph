"""The workspace database. All SQL in the program lives in this module."""
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import terms, urls
from .errors import LinkGraphError
from .model import Document, Fetched, FoundLink, Node

SCHEMA_VERSION = 1
MIGRATIONS: dict[int, str] = {}     # from-version -> SQL script
LEASE_MINUTES = 10
STALE_LOCK_SECONDS = 600
_POSITION_ORDER = ("body", "list", "data", "aside", "nav", "footer")
_NODE_COLUMNS = ", ".join(f.name for f in fields(Node))
_STATUSES = ("discovered", "approved", "fetching", "fetched", "failed", "blocked",
             "needs_login", "skipped", "dismissed")
_SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")
_FTS = "CREATE VIRTUAL TABLE notes_fts USING fts5(node_id UNINDEXED, title, body)"
_FTS_TABLES = {"notes_fts"} | {f"notes_fts_{x}" for x in
                               ("data", "idx", "content", "docsize", "config")}


def utcnow() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _shift(stamp: str, **delta) -> str:
    moved = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ") + timedelta(**delta)
    return moved.strftime("%Y-%m-%dT%H:%M:%SZ")


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


@dataclass(frozen=True)
class Target:
    """A link whose destination has already been given an identity."""

    key: str
    source_id: str
    source_kind: str
    source_root: str
    node_kind: str
    fetch_ref: str
    link: FoundLink
    link_kind: str = "links_to"


class Lock:
    """One writer per workspace."""

    def __init__(self, path: Path):
        self.path = path

    def __enter__(self):
        payload = json.dumps({"pid": os.getpid(), "host": platform.node(),
                              "time": time.time()}).encode()
        for attempt in (1, 2):
            try:
                fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                if attempt == 2 or not self._stale():
                    break
                self.path.unlink(missing_ok=True)
                continue
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
            return self
        raise LinkGraphError("workspace_locked", "Another command is writing to this workspace.",
                             retryable=True)

    def _stale(self) -> bool:
        try:
            holder = json.loads(self.path.read_text())
            pid, host, started = int(holder["pid"]), holder["host"], float(holder["time"])
        except (OSError, ValueError, KeyError, TypeError):
            # Half-written or damaged: only an old file is abandoned.
            try:
                return time.time() - self.path.stat().st_mtime > STALE_LOCK_SECONDS
            except OSError:
                return True
        if host != platform.node():
            return time.time() - started > STALE_LOCK_SECONDS
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        return False

    def __exit__(self, *_):
        self.path.unlink(missing_ok=True)


class Store:
    def __init__(self, db_path: Path, connection: sqlite3.Connection, clock=utcnow):
        self.path = db_path
        self.db = connection
        self.now = clock
        self.has_fts = self._has_table("notes_fts")
        self._depth = 0

    # -- opening ---------------------------------------------------------------

    @classmethod
    def open(cls, workspace: Path, clock=utcnow) -> "Store":
        """Open or create ``<workspace>/.linkgraph/graph.db`` with owner-only access."""
        folder = workspace / ".linkgraph"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        if folder.is_symlink():
            raise LinkGraphError("unsafe_workspace", ".linkgraph must not be a link.")
        os.chmod(folder, 0o700)
        path = folder / "graph.db"
        if path.is_symlink():
            raise LinkGraphError("unsafe_workspace", "graph.db must not be a link.")
        if not path.exists():
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
        os.chmod(path, 0o600)
        db = sqlite3.connect(path, isolation_level=None, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("PRAGMA trusted_schema=OFF")
            if hasattr(db, "setconfig"):                              # Python 3.12 and later
                db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)
                db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_VIEW, False)
            cls._prepare(db, path)
        except sqlite3.DatabaseError as exc:
            db.close()
            raise LinkGraphError("bad_database", "The workspace database cannot be read.") from exc
        except LinkGraphError:
            db.close()
            raise
        return cls(path, db, clock)

    @classmethod
    def _prepare(cls, db: sqlite3.Connection, path: Path) -> None:
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='meta'").fetchone():
            db.executescript("BEGIN;" + _SCHEMA + "COMMIT;")
            try:
                db.execute(_FTS)
            except sqlite3.OperationalError:
                pass                     # this Python has no FTS5; search falls back to LIKE
            return
        cls.check_schema(db, allow_older=True)
        version = int(db.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()[0])
        if version > SCHEMA_VERSION:
            raise LinkGraphError("newer_schema", "This workspace was made by a newer version.")
        if version < SCHEMA_VERSION:
            shutil.copy2(path, path.with_name(f"graph.db.v{version}.bak"))
            for step in range(version, SCHEMA_VERSION):
                db.executescript("BEGIN;" + MIGRATIONS[step] + "COMMIT;")
            db.execute("UPDATE meta SET value=? WHERE key='schema_version'", (str(SCHEMA_VERSION),))
        cls.check_schema(db)

    @staticmethod
    def check_schema(db: sqlite3.Connection, allow_older: bool = False) -> None:
        """Accept only the objects we create. Anything else was planted.

        Before a migration only triggers, views and unknown names are refused.
        """
        def objects(connection):
            return {(r[0], r[1], " ".join((r[2] or "").split())) for r in connection.execute(
                "SELECT type, name, sql FROM sqlite_schema")}

        reference = sqlite3.connect(":memory:")
        try:
            reference.executescript(_SCHEMA)
            try:
                reference.execute(_FTS)
            except sqlite3.OperationalError:
                pass
            expected = objects(reference)
        finally:
            reference.close()
        names = {(kind, name) for kind, name, _ in expected}
        for kind, name, sql in objects(db):
            if (kind, name, sql) in expected or (
                    kind == "table" and name in _FTS_TABLES - {"notes_fts"}):
                continue
            if allow_older and kind in ("table", "index") and (kind, name) in names:
                continue
            raise LinkGraphError("unsafe_workspace",
                                 "The database holds objects that we never create.")

    def close(self) -> None:
        self.db.close()

    def lock(self) -> Lock:
        return Lock(self.path.parent / "lock")

    @contextmanager
    def transaction(self):
        """All or nothing. Nested uses join the outer transaction."""
        if self._depth:
            yield
            return
        self.db.execute("BEGIN IMMEDIATE")
        self._depth = 1
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        else:
            self.db.execute("COMMIT")
        finally:
            self._depth = 0

    def _has_table(self, name: str) -> bool:
        return bool(self.db.execute("SELECT 1 FROM sqlite_schema WHERE name=?", (name,)).fetchone())

    def _all(self, sql: str, args=()) -> list[dict]:
        return [dict(row) for row in self.db.execute(sql, args)]

    # -- sources and nodes -----------------------------------------------------

    def ensure_source(self, kind: str, root_ref: str) -> str:
        source = urls.source_id(kind, root_ref)
        self.db.execute(
            "INSERT OR IGNORE INTO sources(source_id,kind,root_ref,created_at) VALUES(?,?,?,?)",
            (source, kind, root_ref, self.now()))
        return source

    def source(self, source: str) -> dict:
        row = self.db.execute("SELECT * FROM sources WHERE source_id=?", (source,)).fetchone()
        return dict(row) if row else {}

    def sources(self) -> list[dict]:
        return self._all("SELECT * FROM sources ORDER BY source_id")

    def set_source(self, source: str, *, version_ref: str | None = None,
                   config: dict | None = None) -> None:
        if version_ref is not None:
            self.db.execute("UPDATE sources SET version_ref=? WHERE source_id=?",
                            (version_ref, source))
        if config is not None:
            self.db.execute("UPDATE sources SET config_json=? WHERE source_id=?",
                            (json.dumps(config, sort_keys=True), source))

    def node(self, node_id: str) -> Node | None:
        row = self.db.execute(f"SELECT {_NODE_COLUMNS} FROM nodes WHERE node_id=?",
                              (node_id,)).fetchone()
        return Node(**dict(row)) if row else None

    def node_by_key(self, key: str) -> Node | None:
        """Look up a key, following aliases."""
        row = self.db.execute(
            f"SELECT {_NODE_COLUMNS} FROM nodes WHERE node_key=?1 OR node_id="
            "(SELECT node_id FROM aliases WHERE alias_key=?1)", (key,)).fetchone()
        return Node(**dict(row)) if row else None

    def nodes(self, status: str | None = None) -> list[Node]:
        sql = f"SELECT {_NODE_COLUMNS} FROM nodes"
        args: tuple = ()
        if status:
            sql, args = sql + " WHERE status=?", (status,)
        return [Node(**dict(r)) for r in self.db.execute(sql + " ORDER BY node_id", args)]

    def ensure_node(self, key: str, source_id: str, kind: str, fetch_ref: str, *,
                    origin: str, status: str, depth: int = 0, access: str = "public") -> Node:
        """Find the node for ``key`` or create it. A shorter route lowers the depth."""
        found = self.node_by_key(key)
        if found:
            if depth < found.depth:
                self.db.execute("UPDATE nodes SET depth=? WHERE node_id=?", (depth, found.node_id))
            if access == "private" and found.access != "private":
                self.update_node(found.node_id, access="private")   # never the other way
            return self.node(found.node_id)
        node_id = urls.node_id(key)
        now = self.now()
        self.db.execute(
            "INSERT INTO nodes(node_id,node_key,source_id,kind,fetch_ref,status,origin,access,"
            "depth,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (node_id, key, source_id, kind, fetch_ref, status, origin, access, depth, now, now))
        return self.node(node_id)

    def update_node(self, node_id: str, **values) -> None:
        allowed = {"kind", "fetch_ref", "title", "description", "status", "status_reason", "origin",
                   "access", "depth", "note_path", "lease_until", "attempts"}
        if not values or set(values) - allowed:
            raise ValueError(f"cannot update {set(values) - allowed}")
        names = sorted(values)
        self.db.execute(
            f"UPDATE nodes SET {', '.join(n + '=?' for n in names)}, updated_at=? WHERE node_id=?",
            (*[values[n] for n in names], self.now(), node_id))

    def set_status(self, node_id: str, status: str, reason: str | None = None) -> None:
        if status not in _STATUSES:
            raise ValueError(status)
        self.update_node(node_id, status=status, status_reason=reason, lease_until=None)

    def mark_fetching(self, node_id: str) -> None:
        self.db.execute(
            "UPDATE nodes SET status='fetching', status_reason=NULL, lease_until=?, "
            "attempts=attempts+1, updated_at=? WHERE node_id=?",
            (_shift(self.now(), minutes=LEASE_MINUTES), self.now(), node_id))

    def release_expired_leases(self) -> int:
        """A command that died leaves nodes 'fetching'; give them back."""
        return self.db.execute(
            "UPDATE nodes SET status='approved', lease_until=NULL WHERE status='fetching' "
            "AND (lease_until IS NULL OR lease_until < ?)", (self.now(),)).rowcount

    def approved(self, limit: int, ids: list[str] | None = None) -> list[Node]:
        if ids is not None:
            found = [self.node(i) for i in ids]
            return [n for n in found if n][:limit]
        rows = self.db.execute(
            f"SELECT {_NODE_COLUMNS} FROM nodes WHERE status='approved' "
            "ORDER BY depth, rowid LIMIT ?", (limit,))
        return [Node(**dict(r)) for r in rows]

    def files_of(self, source: str) -> dict[str, str]:
        """Relative path -> node id, for the files of one folder or repository."""
        rows = self.db.execute(
            "SELECT fetch_ref, node_id FROM nodes WHERE source_id=? AND kind IN ('file','pdf','json')"
            " ORDER BY fetch_ref", (source,))
        return dict(rows.fetchall())

    def has_approved_suggestion(self, node_id: str) -> bool:
        return bool(self.db.execute(
            "SELECT 1 FROM suggestions WHERE node_id=? AND decision='approved'",
            (node_id,)).fetchone())

    def add_alias(self, key: str, node_id: str, reason: str) -> None:
        owner = self.db.execute("SELECT node_id FROM nodes WHERE node_key=?", (key,)).fetchone()
        if owner is None:
            self.db.execute("INSERT OR REPLACE INTO aliases VALUES(?,?,?,?)",
                            (key, node_id, reason, self.now()))

    # -- identity --------------------------------------------------------------

    def rekey(self, node_id: str, new_key: str, reason: str) -> None:
        """Give a node a new identity and keep the old one as an alias. The id stays."""
        with self.transaction():
            old = self.node(node_id).node_key
            self.db.execute("DELETE FROM aliases WHERE alias_key=?", (new_key,))
            self.db.execute("UPDATE nodes SET node_key=?, updated_at=? WHERE node_id=?",
                            (new_key, self.now(), node_id))
            self.add_alias(old, node_id, reason)

    def merge_nodes(self, from_id: str, into_id: str, reason: str = "redirect") -> None:
        """Move everything that belongs to ``from_id`` onto ``into_id``."""
        if from_id == into_id:
            return
        with self.transaction():
            gone, kept = self.node(from_id), self.node(into_id)
            for side, other in (("src_id", "dst_id"), ("dst_id", "src_id")):
                for link in self._all(f"SELECT * FROM links WHERE {side}=?", (from_id,)):
                    self._move_link(link, side, other, into_id)
            self.db.execute("UPDATE snapshots SET node_id=? WHERE node_id=?", (into_id, from_id))
            self.db.execute("UPDATE aliases SET node_id=? WHERE node_id=?", (into_id, from_id))
            self.db.execute("UPDATE OR IGNORE suggestions SET node_id=? WHERE node_id=?",
                            (into_id, from_id))
            self.db.execute("UPDATE owned_files SET node_id=? WHERE node_id=?", (into_id, from_id))
            if self.has_fts:
                self.db.execute("DELETE FROM notes_fts WHERE node_id=?", (from_id,))
            newest = self.db.execute(
                "SELECT snapshot_id FROM snapshots WHERE node_id=? "
                "ORDER BY fetched_at DESC, snapshot_id DESC LIMIT 1", (into_id,)).fetchone()
            self.db.execute("DELETE FROM nodes WHERE node_id=?", (from_id,))
            self.db.execute(
                "UPDATE nodes SET current_snapshot_id=?, depth=?, origin=?, access=?, "
                "status=?, updated_at=? WHERE node_id=?",
                (newest[0] if newest else None, min(gone.depth, kept.depth),
                 "user" if "user" in (gone.origin, kept.origin) else kept.origin,
                 "private" if "private" in (gone.access, kept.access) else "public",
                 "fetched" if "fetched" in (gone.status, kept.status) else kept.status,
                 self.now(), into_id))
            self.add_alias(gone.node_key, into_id, reason)

    def _move_link(self, link: dict, side: str, other: str, into_id: str) -> None:
        if link[other] == into_id or link["closed_at"] is not None:
            self.db.execute(f"UPDATE links SET {side}=? WHERE link_id=?", (into_id, link["link_id"]))
            return
        twin = self.db.execute(
            f"SELECT * FROM links WHERE {side}=? AND {other}=? AND kind=? AND closed_at IS NULL",
            (into_id, link[other], link["kind"])).fetchone()
        if twin is None:
            self.db.execute(f"UPDATE links SET {side}=? WHERE link_id=?", (into_id, link["link_id"]))
            return
        self.db.execute(
            "UPDATE links SET occurrences=occurrences+?, first_seen_at=MIN(first_seen_at,?), "
            "last_seen_at=MAX(last_seen_at,?) WHERE link_id=?",
            (link["occurrences"], link["first_seen_at"], link["last_seen_at"], twin["link_id"]))
        self.db.execute("DELETE FROM links WHERE link_id=?", (link["link_id"],))

    # -- saving a page ---------------------------------------------------------

    def snapshot(self, node_id: str) -> dict | None:
        row = self.db.execute(
            "SELECT s.* FROM snapshots s JOIN nodes n ON n.current_snapshot_id=s.snapshot_id "
            "WHERE n.node_id=?", (node_id,)).fetchone()
        return dict(row) if row else None

    def touch(self, node_id: str) -> None:
        """A 304: nothing changed, only the time we looked."""
        with self.transaction():
            current = self.snapshot(node_id)
            self.db.execute("UPDATE snapshots SET last_checked_at=? WHERE snapshot_id=?",
                            (self.now(), current["snapshot_id"]))
            self.set_status(node_id, "fetched")

    def save_page(self, node_id: str, fetched: Fetched, document: Document,
                  targets: list[Target], *, complete: bool, warnings: tuple[str, ...] = (),
                  at: str | None = None) -> None:
        """Store one page, its links, terms and search text in a single transaction."""
        now = at or self.now()
        digest = content_hash(document.markdown)
        with self.transaction():
            node = self.node(node_id)
            current = self.snapshot(node_id)
            if current and current["content_hash"] == digest:
                snapshot = current["snapshot_id"]
                self.db.execute(
                    "UPDATE snapshots SET last_checked_at=?, etag=?, last_modified=?, complete=?, "
                    "warnings_json=? WHERE snapshot_id=?",
                    (now, fetched.etag, fetched.last_modified, int(complete),
                     json.dumps(list(warnings)), snapshot))
            else:
                snapshot = self._insert_snapshot(node_id, fetched, document, digest, complete,
                                                 warnings, now)
                self._index(node_id, document)
            self._save_links(node, targets, snapshot, now,
                             close_missing=complete and document.links_complete)
            self.db.execute(
                "UPDATE nodes SET title=?, description=?, current_snapshot_id=?, status='fetched', "
                "status_reason=NULL, lease_until=NULL, updated_at=? WHERE node_id=?",
                (document.title, document.description, snapshot, now, node_id))

    def _insert_snapshot(self, node_id, fetched, document, digest, complete, warnings, now) -> int:
        words = terms.term_counts(document.body_without_links)
        seen = {r[0] for r in self.db.execute(
            "SELECT DISTINCT term FROM page_terms WHERE node_id != ?", (node_id,))}
        share = len(set(words) - seen) / len(words) if words else None
        return self.db.execute(
            "INSERT INTO snapshots(node_id,fetched_at,last_checked_at,via,http_status,final_url,"
            "redirects_json,mime,etag,last_modified,content_hash,word_count,complete,warnings_json,"
            "new_term_share,body_markdown) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (node_id, now, now, fetched.via, fetched.status, fetched.final_ref,
             json.dumps(list(fetched.redirects)), fetched.mime, fetched.etag, fetched.last_modified,
             digest, len(document.markdown.split()), int(complete), json.dumps(list(warnings)),
             share, document.markdown)).lastrowid

    def _index(self, node_id: str, document: Document) -> None:
        self.db.execute("DELETE FROM page_terms WHERE node_id=?", (node_id,))
        counts = terms.term_counts(document.body_without_links)
        headings = set(terms.tokenize(" ".join((document.title, *document.headings))))
        self.db.executemany(
            "INSERT INTO page_terms VALUES(?,?,?,?)",
            [(node_id, term, counts.get(term, 0), int(term in headings))
             for term in sorted(set(counts) | headings)])
        if self.has_fts:
            self.db.execute("DELETE FROM notes_fts WHERE node_id=?", (node_id,))
            self.db.execute("INSERT INTO notes_fts VALUES(?,?,?)",
                            (node_id, document.title, document.markdown))

    def _save_links(self, node: Node, targets: list[Target], snapshot: int, now: str,
                    close_missing: bool) -> None:
        grouped: dict[tuple[str, str], list] = {}
        for target in targets:
            found = self.node_by_key(target.key)
            if found is None:
                self.ensure_source(target.source_kind, target.source_root)
            dst = self.ensure_node(
                target.key, target.source_id, target.node_kind, target.fetch_ref,
                origin="container" if target.link_kind == "contains" else "link",
                status="discovered", depth=node.depth + 1)
            if dst.node_id == node.node_id:
                continue
            grouped.setdefault((dst.node_id, target.link_kind), []).append(target.link)
        for (dst_id, kind), found_links in grouped.items():
            best = min(found_links, key=lambda x: _POSITION_ORDER.index(x.position))
            values = (best.anchor[:200], best.section[:200], best.context[:300], best.locator[:200],
                      best.position, len(found_links), int(all(x.nofollow for x in found_links)),
                      now, snapshot)
            updated = self.db.execute(
                "UPDATE links SET anchor=?,section=?,context=?,locator=?,position=?,occurrences=?,"
                "nofollow=?,last_seen_at=?,last_snapshot_id=? "
                "WHERE src_id=? AND dst_id=? AND kind=? AND closed_at IS NULL",
                (*values, node.node_id, dst_id, kind)).rowcount
            if not updated:
                self.db.execute(
                    "INSERT INTO links(src_id,dst_id,kind,anchor,section,context,locator,position,"
                    "occurrences,nofollow,first_seen_at,last_seen_at,first_snapshot_id,"
                    "last_snapshot_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (node.node_id, dst_id, kind, *values[:7], now, now, snapshot, snapshot))
        if close_missing:
            for row in self._all("SELECT link_id,dst_id,kind FROM links WHERE src_id=? AND "
                                 "closed_at IS NULL", (node.node_id,)):
                if (row["dst_id"], row["kind"]) not in grouped:
                    self.db.execute("UPDATE links SET closed_at=? WHERE link_id=?",
                                    (now, row["link_id"]))

    # -- reading ---------------------------------------------------------------

    def links(self, *, open_only: bool = False) -> list[dict]:
        where = " WHERE closed_at IS NULL" if open_only else ""
        return self._all(f"SELECT * FROM links{where} ORDER BY src_id, dst_id, kind, link_id")

    def current_snapshots(self) -> dict[str, dict]:
        rows = self._all("SELECT s.* FROM snapshots s JOIN nodes n "
                         "ON n.current_snapshot_id=s.snapshot_id")
        return {row["node_id"]: row for row in rows}

    def private_only_targets(self) -> set[str]:
        """Nodes never read, known only because a private page linked to them."""
        return {r[0] for r in self.db.execute(
            "SELECT n.node_id FROM nodes n WHERE n.current_snapshot_id IS NULL "
            "AND n.origin!='user' "
            "AND NOT EXISTS(SELECT 1 FROM links l JOIN nodes s ON s.node_id=l.src_id "
            "WHERE l.dst_id=n.node_id AND s.access='public')")}

    def counts(self) -> dict[str, int]:
        return dict(self.db.execute(
            "SELECT status, COUNT(*) FROM nodes GROUP BY status ORDER BY status").fetchall())

    def search(self, query: str, limit: int = 20) -> list[str]:
        """Node ids of read pages that mention every word of ``query``."""
        words = query.split()
        if not words:
            return []
        if self.has_fts:
            match = " ".join('"' + w.replace('"', '""') + '"' for w in words)
            rows = self.db.execute(
                "SELECT node_id FROM notes_fts WHERE notes_fts MATCH ? ORDER BY rank, node_id "
                "LIMIT ?", (match, limit))
        else:
            clause = " AND ".join("(IFNULL(n.title,'')||' '||s.body_markdown) LIKE ? ESCAPE '\\'"
                                  for _ in words)
            likes = ["%" + w.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
                     for w in words]
            rows = self.db.execute(
                "SELECT n.node_id FROM nodes n JOIN snapshots s "
                f"ON s.snapshot_id=n.current_snapshot_id WHERE {clause} ORDER BY n.node_id LIMIT ?",
                (*likes, limit))
        return [r[0] for r in rows]

    # -- what scoring reads ------------------------------------------------------

    def read_nodes(self) -> list[Node]:
        """Every node that has been read at least once."""
        return [Node(**dict(r)) for r in self.db.execute(
            f"SELECT {_NODE_COLUMNS} FROM nodes WHERE current_snapshot_id IS NOT NULL "
            "ORDER BY node_id")]

    def term_totals(self) -> dict[str, int]:
        """How often each term occurs across the pages read."""
        return dict(self.db.execute(
            "SELECT term, SUM(tf) FROM page_terms GROUP BY term ORDER BY term").fetchall())

    def strongest_terms(self, limit: int) -> list[str]:
        """Top terms of the pages the user gave; title and heading words count three times."""
        return [r[0] for r in self.db.execute(
            "SELECT p.term FROM page_terms p JOIN nodes n ON n.node_id=p.node_id "
            "WHERE n.origin='user' GROUP BY p.term "
            "ORDER BY SUM(CASE WHEN p.in_title THEN 3 * MAX(p.tf, 1) ELSE p.tf END) DESC, p.term "
            "LIMIT ?", (limit,))]

    # -- assessments and suggestions -------------------------------------------

    def substantive_pages(self, min_words: int) -> list[str]:
        """Read pages that are complete and long enough to count as knowledge."""
        return [r[0] for r in self.db.execute(
            "SELECT n.node_id FROM nodes n JOIN snapshots s ON s.snapshot_id=n.current_snapshot_id "
            "WHERE s.complete=1 AND s.word_count>=? ORDER BY n.node_id", (min_words,))]

    def prominent_terms(self, node_ids: list[str]) -> set[str]:
        """Terms in a title or heading, or at least 3 times, on one of these pages."""
        return {r[0] for r in self.db.execute(
            "SELECT DISTINCT term FROM page_terms WHERE (in_title=1 OR tf>=3) "
            "AND node_id IN (SELECT value FROM json_each(?))", (json.dumps(node_ids),))}

    def first_read_shares(self, node_ids: list[str]) -> list[float]:
        """Share of new terms of each page when it was first read, oldest first."""
        rows = self._all(
            "SELECT node_id, new_term_share FROM snapshots WHERE node_id IN "
            "(SELECT value FROM json_each(?)) ORDER BY fetched_at, snapshot_id",
            (json.dumps(node_ids),))
        first: dict[str, float | None] = {}
        for row in rows:
            first.setdefault(row["node_id"], row["new_term_share"])
        return [share for share in first.values() if share is not None]

    def pages_about(self, words: list[str], node_ids: list[str], limit: int) -> list[str]:
        """Of ``node_ids``, the pages that use ``words`` most."""
        return [r[0] for r in self.db.execute(
            "SELECT node_id FROM page_terms WHERE node_id IN (SELECT value FROM json_each(?)) "
            "AND term IN (SELECT value FROM json_each(?)) GROUP BY node_id "
            "ORDER BY SUM(tf) DESC, node_id LIMIT ?",
            (json.dumps(node_ids), json.dumps(words), limit))]

    def goal_id(self) -> int | None:
        row = self.db.execute(
            "SELECT goal_id FROM goals WHERE active=1 ORDER BY goal_id DESC LIMIT 1").fetchone()
        return row[0] if row else None

    def save_assessment(self, verdict: str, reason_code: str, inputs: dict,
                        rows: list[tuple[str, float, dict, list]]) -> tuple[int, list[int]]:
        """Store a verdict and its ranked (node_id, score, parts, reasons) rows."""
        with self.transaction():
            assessment = self.db.execute(
                "INSERT INTO assessments(goal_id,verdict,reason_code,inputs_json,created_at) "
                "VALUES(?,?,?,?,?)", (self.goal_id(), verdict, reason_code,
                                      json.dumps(inputs, sort_keys=True), self.now())).lastrowid
            ids = [self.db.execute(
                "INSERT INTO suggestions(assessment_id,node_id,rank,score,parts_json,reasons_json) "
                "VALUES(?,?,?,?,?,?)", (assessment, node_id, rank, score,
                                        json.dumps(parts, sort_keys=True), json.dumps(reasons))
            ).lastrowid for rank, (node_id, score, parts, reasons) in enumerate(rows, 1)]
        return assessment, ids

    def assessment(self, assessment_id: int) -> dict | None:
        row = self.db.execute("SELECT * FROM assessments WHERE assessment_id=?",
                              (assessment_id,)).fetchone()
        return dict(row) if row else None

    def suggestions(self, assessment_id: int) -> list[dict]:
        return self._all("SELECT * FROM suggestions WHERE assessment_id=? ORDER BY rank",
                         (assessment_id,))

    def save_judgement(self, assessment_id: int, judgement: dict, verdict: str,
                       reason_code: str) -> None:
        with self.transaction():
            self.db.execute(
                "UPDATE assessments SET judgement_json=?, verdict=?, reason_code=? "
                "WHERE assessment_id=?",
                (json.dumps(judgement, sort_keys=True), verdict, reason_code, assessment_id))
            self.db.execute("UPDATE suggestions SET rating=NULL WHERE assessment_id=?",
                            (assessment_id,))
            self.db.executemany(
                "UPDATE suggestions SET rating=? WHERE assessment_id=? AND suggestion_id=?",
                [(r["rating"], assessment_id, r["suggestion_id"]) for r in judgement["ratings"]])

    def current_suggestions(self) -> tuple[dict | None, list[dict]]:
        """The latest assessment and its suggestions still waiting for an answer, best first:
        Claude's rating if there is one, then score."""
        row = self.db.execute(
            "SELECT * FROM assessments ORDER BY assessment_id DESC LIMIT 1").fetchone()
        if row is None:
            return None, []
        return dict(row), self._all(
            "SELECT s.* FROM suggestions s JOIN nodes n ON n.node_id=s.node_id "
            "WHERE s.assessment_id=? AND s.decision='pending' AND n.status='discovered' "
            "ORDER BY IFNULL(s.rating,-1) DESC, s.score DESC, s.rank", (row["assessment_id"],))

    def suggestion(self, suggestion_id: int) -> dict | None:
        row = self.db.execute("SELECT * FROM suggestions WHERE suggestion_id=?",
                              (suggestion_id,)).fetchone()
        return dict(row) if row else None

    def record_decision(self, suggestion_id: int, decision: str) -> None:
        """The user's answer. Approval only marks the page; fetching is a separate step."""
        status = {"approved": "approved", "dismissed": "dismissed"}[decision]
        with self.transaction():
            row = self.suggestion(suggestion_id)
            self.db.execute("UPDATE suggestions SET decision=?, decided_at=? "
                            "WHERE suggestion_id=?", (decision, self.now(), suggestion_id))
            self.set_status(row["node_id"], status)

    # -- goal, hosts, owned files ----------------------------------------------

    def set_goal(self, text: str) -> None:
        current = self.goal()
        if current == text:
            return
        with self.transaction():
            self.db.execute("UPDATE goals SET active=0")
            self.db.execute("INSERT INTO goals(text,terms_json,created_at) VALUES(?,?,?)",
                            (text, json.dumps(sorted(set(terms.tokenize(text)))), self.now()))

    def goal(self) -> str | None:
        row = self.db.execute(
            "SELECT text FROM goals WHERE active=1 ORDER BY goal_id DESC LIMIT 1").fetchone()
        return row[0] if row else None

    def hosts(self) -> dict[str, dict]:
        return {r["origin"]: r for r in self._all("SELECT * FROM hosts")}

    def save_host(self, origin: str, state: str, body: str | None, fetched_at: str) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO hosts(origin,robots_body,robots_state,robots_fetched_at) "
            "VALUES(?,?,?,?)", (origin, body, state, fetched_at))

    def owned(self) -> dict[str, dict]:
        return {r["rel_path"]: r for r in self._all("SELECT * FROM owned_files")}

    def own(self, rel_path: str, node_id: str | None, written_hash: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO owned_files VALUES(?,?,?,?)",
                        (rel_path, node_id, written_hash, self.now()))

    def disown(self, rel_path: str) -> None:
        self.db.execute("DELETE FROM owned_files WHERE rel_path=?", (rel_path,))

    def forget(self, node_id: str) -> None:
        """Remove one page, and the never-read targets that only it led to."""
        with self.transaction():
            if self.has_fts:
                self.db.execute("DELETE FROM notes_fts WHERE node_id=?", (node_id,))
            self.db.execute("DELETE FROM links WHERE src_id=?1 OR dst_id=?1", (node_id,))
            self.db.execute("DELETE FROM nodes WHERE node_id=?", (node_id,))
            self.db.execute(
                "DELETE FROM nodes WHERE current_snapshot_id IS NULL AND origin!='user' AND "
                "node_id NOT IN (SELECT dst_id FROM links)")
