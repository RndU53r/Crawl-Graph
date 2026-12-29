"""Markdown notes for Obsidian. Only files we created, and unchanged by the user, are written."""
import json
from pathlib import Path

from ..model import REASON_TEXT, Node, RenderOptions, RenderResult
from ..sanitize import escape_label, neutralise_value, safe_markdown
from ..store import content_hash
from .common import group_of, inside, link_target, redact_text, slug, web_url, write_atomic

START = "<!-- linkgraph:start -->"
END = "<!-- linkgraph:end -->\n"
_LIST_LIMIT = 200


class VaultRenderer:
    name = "vault"

    def render(self, store, out: Path, options: RenderOptions) -> RenderResult:
        result = RenderResult()
        nodes = {n.node_id: n for n in store.nodes()}
        snapshots = store.current_snapshots()
        sources = {s["source_id"]: s for s in store.sources()}
        read = [n for n in nodes.values() if n.current_snapshot_id is not None]
        paths = {n.node_id: n.note_path for n in nodes.values() if n.note_path}
        for node in sorted(read, key=lambda n: (n.created_at, n.node_id)):
            if node.node_id not in paths:
                paths[node.node_id] = self._new_path(out, node, sources, set(paths.values()))
                store.update_node(node.node_id, note_path=paths[node.node_id])
        outgoing, incoming = {}, {}
        for link in store.links(open_only=True):
            outgoing.setdefault(link["src_id"], []).append(link)
            incoming.setdefault(link["dst_id"], []).append(link)
        owned = store.owned()
        for node in read:
            text = self._note(node, nodes, snapshots, paths, outgoing, incoming)
            self._write(store, out, paths[node.node_id], node.node_id, text, owned, result)
        self._write(store, out, "Start here.md", None,
                    self._start(store, nodes, snapshots, paths), owned, result)
        self._write(store, out, "Suggestions.md", None, self._suggestions(store, nodes),
                    owned, result)
        return result

    def _new_path(self, out: Path, node: Node, sources: dict, taken: set) -> str:
        source = sources[node.source_id]
        if source["kind"] in ("folder", "repo"):
            folder = f"files/{slug(group_of(node, source), 'files')}"
        else:
            folder = f"pages/{_host_folder(group_of(node, source))}"
        title = slug(redact_text(node.title or ""))
        digits = node.node_id.removeprefix("n_")
        for length in (8, 12, 16):
            path = f"{folder}/{title}--{digits[:length]}.md"
            if path not in taken and not (out / path).exists():
                return path
        return f"{folder}/{title}--{digits}-2.md"

    def _note(self, node, nodes, snapshots, paths, outgoing, incoming) -> str:
        snapshot = snapshots[node.node_id]
        url = web_url(node) or node.fetch_ref
        title = redact_text(node.title or url)
        front = {"title": neutralise_value(title), "url": neutralise_value(url),
                 "status": node.status, "kind": node.kind, "access": node.access,
                 "fetched_at": neutralise_value(snapshot["fetched_at"]),
                 "words": snapshot["word_count"],
                 "warnings": [neutralise_value(w) for w in json.loads(snapshot["warnings_json"])],
                 "tags": [f"linkgraph/{node.status}"]}
        lines = ["---"]
        lines += [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in front.items()]
        lines += ["---", START, f"# {escape_label(title, 300)}", "",
                  safe_markdown(redact_text(snapshot["body_markdown"])), ""]

        read, other = [], []
        for link in outgoing.get(node.node_id, []):
            target = nodes[link["dst_id"]]
            if target.current_snapshot_id is not None:
                section = f' in "{escape_label(redact_text(link["section"]), 80)}"' \
                    if link["section"] else ""
                read.append(f"- {_wikilink(target, paths)}{section}")
            else:
                label = escape_label(redact_text(link["anchor"]) or web_url(target)
                                     or target.fetch_ref, 120)
                address = web_url(target)
                other.append(f"- [{label}]({link_target(address)})" if address else f"- {label}")
        back = [f"- {_wikilink(nodes[x['src_id']], paths)}"
                for x in incoming.get(node.node_id, [])
                if nodes[x["src_id"]].current_snapshot_id is not None]
        for heading, items in (("Links to pages you have read", read), ("Linked from", back),
                               ("Other links", other)):
            if items:
                items = sorted(set(items))
                lines += [f"## {heading}", *items[:_LIST_LIMIT]]
                if len(items) > _LIST_LIMIT:
                    lines.append(f"- and {len(items) - _LIST_LIMIT} more")
                lines.append("")
        return "\n".join(lines).rstrip("\n") + "\n" + END

    def _suggestions(self, store, nodes) -> str:
        assessment, waiting = store.current_suggestions()
        lines = [START, "# Suggestions", ""]
        if assessment:
            lines += [f"**Verdict:** {assessment['verdict']}. "
                      f"{REASON_TEXT.get(assessment['reason_code'], '')}".rstrip(), ""]
        if not waiting:
            lines.append("No suggestions waiting." if assessment else "No suggestions yet.")
        for row in waiting:
            node = nodes[row["node_id"]]
            address = web_url(node)
            label = escape_label(redact_text(address or node.fetch_ref), 120)
            link = f"[{label}]({link_target(address)})" if address else label
            rating = f", rated {row['rating']} of 5" if row["rating"] is not None else ""
            lines.append(f"- **S{row['suggestion_id']}** {link} (score {row['score']:.2f}{rating})")
            lines += [f"  - {escape_label(redact_text(r), 300)}"
                      for r in json.loads(row["reasons_json"])]
        return "\n".join(lines).rstrip("\n") + "\n" + END

    def _start(self, store, nodes, snapshots, paths) -> str:
        counts: dict[str, int] = {}
        for node in nodes.values():
            counts[node.status] = counts.get(node.status, 0) + 1
        lines = [START, "# Start here", ""]
        goal = store.goal()
        lines += [f"**Goal:** {escape_label(redact_text(goal), 500)}" if goal else "No goal set.", ""]
        assessment, _ = store.current_suggestions()
        if assessment:
            lines += [f"**Verdict:** {assessment['verdict']}. "
                      f"{REASON_TEXT.get(assessment['reason_code'], '')}".rstrip(), ""]
        lines += [f"- {status}: {count}" for status, count in sorted(counts.items())]
        lines += ["", "[Open the graph](graph.html) · [[Suggestions]]", ""]
        recent = sorted(snapshots, key=lambda i: (snapshots[i]["fetched_at"], i), reverse=True)
        if recent:
            lines.append("## Recently read")
            lines += [f"- {_wikilink(nodes[i], paths)}" for i in recent[:10] if i in nodes]
        return "\n".join(lines).rstrip("\n") + "\n" + END

    def _write(self, store, out, relative, node_id, generated, owned, result) -> None:
        """Write the generated block, keeping whatever the user added after it."""
        path = inside(out, relative)
        record = owned.get(relative)
        tail = ""
        if path.exists():
            try:
                existing = path.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError):
                result.conflicts.append(relative)
                return
            head, marker, tail = existing.partition(END)
            current = head + marker
            ours = record and marker and content_hash(current) == record["written_hash"]
            # Identical content means we wrote it and were stopped before recording it.
            if not ours and current != generated:
                result.conflicts.append(relative)
                return
        if write_atomic(path, generated + tail):
            result.written.append(path)
        digest = content_hash(generated)
        if not record or record["written_hash"] != digest:
            store.own(relative, node_id, digest)


def _wikilink(node: Node, paths: dict) -> str:
    target = paths[node.node_id].removesuffix(".md")
    return f"[[{target}|{escape_label(redact_text(node.title or 'untitled'), 80)}]]"


def _host_folder(host: str) -> str:
    cleaned = "".join(c if c.isascii() and (c.isalnum() or c in ".-") else "-" for c in host)
    return cleaned.strip(".-") or "site"
