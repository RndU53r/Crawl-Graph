"""graph.json: the stable file other tools may read."""
import json
from pathlib import Path

from ..model import RenderOptions, RenderResult
from ..sanitize import clean_inline
from .common import group_of, hidden_nodes, inside, redact_text, web_url, write_atomic


def build(store, options: RenderOptions) -> dict:
    nodes = store.nodes()
    hidden = hidden_nodes(store, nodes, options.include_private)
    shown = [n for n in nodes if n.node_id not in hidden]
    ids = {n.node_id for n in shown}
    snapshots = store.current_snapshots()
    sources = {s["source_id"]: s for s in store.sources()}
    edges, seen = [], set()
    degree_in: dict[str, int] = {}
    degree_out: dict[str, int] = {}
    ordered = sorted(store.links(), key=lambda x: (x["src_id"], x["dst_id"], x["kind"],
                                                   x["closed_at"] is not None, x["link_id"]))
    for link in ordered:
        key = (link["src_id"], link["dst_id"], link["kind"])
        if key in seen or link["src_id"] not in ids or link["dst_id"] not in ids:
            continue
        seen.add(key)               # the open row sorts first and stands for the pair
        closed = link["closed_at"] is not None
        if not closed:
            degree_out[link["src_id"]] = degree_out.get(link["src_id"], 0) + 1
            degree_in[link["dst_id"]] = degree_in.get(link["dst_id"], 0) + 1
        edges.append({"from": link["src_id"], "to": link["dst_id"], "kind": link["kind"],
                      "anchor": clean_inline(redact_text(link["anchor"])),
                      "count": link["occurrences"], "closed": closed})
    assessment, waiting = store.current_suggestions()
    suggested = {row["node_id"]: {
        "id": row["suggestion_id"], "score": row["score"], "rating": row["rating"],
        "reasons": [clean_inline(redact_text(r), 300) for r in json.loads(row["reasons_json"])]}
        for row in waiting}
    items, stamp = [], ""
    for node in sorted(shown, key=lambda n: n.node_id):
        snapshot = snapshots.get(node.node_id)
        if snapshot:
            stamp = max(stamp, snapshot["last_checked_at"])
        url = web_url(node)
        fallback = url or (node.fetch_ref if node.fetch_ref != "." else
                           group_of(node, sources[node.source_id]))
        items.append({
            "id": node.node_id, "title": clean_inline(redact_text(node.title or fallback), 300),
            "url": url, "note": node.note_path, "kind": node.kind, "status": node.status,
            "reason": node.status_reason, "group": group_of(node, sources[node.source_id]),
            "depth": node.depth, "in": degree_in.get(node.node_id, 0),
            "out": degree_out.get(node.node_id, 0),
            "words": snapshot["word_count"] if snapshot else 0,
            "fetched_at": snapshot["fetched_at"] if snapshot else None, "suggestion": suggested.get(node.node_id)})
    goal = store.goal()
    return {"format": "link-graph", "version": "1.0", "generated_at": options.now or stamp,
            "goal": redact_text(goal) if goal else None, "assessment": {"id": assessment["assessment_id"], "verdict": assessment["verdict"],
                                             "reason_code": assessment["reason_code"]}
            if assessment else None,
            "hidden_private": len(hidden), "nodes": items, "edges": edges}


class GraphJsonRenderer:
    name = "graph_json"

    def render(self, store, out: Path, options: RenderOptions) -> RenderResult:
        path = inside(out, "graph.json")
        text = json.dumps(build(store, options), indent=1, ensure_ascii=False, sort_keys=True)
        result = RenderResult()
        if write_atomic(path, text + "\n"):
            result.written.append(path)
        return result
