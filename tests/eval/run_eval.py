"""Does the score put useful links nearer the top than chance or page order? See README.md.

    uv run python tests/eval/run_eval.py                      # report
    uv run python tests/eval/run_eval.py --capture WS NAME    # save a crawled workspace as a case
"""
import json
import sys
import tempfile
from pathlib import Path

from linkgraph import terms, urls
from linkgraph.model import Document, Fetched, FoundLink
from linkgraph.store import Store, Target
from linkgraph.suggest.score import rank

CASES = Path(__file__).parent / "cases"
TOP = 5


def capture(workspace: Path, name: str) -> None:
    """Keep what scoring reads: link labels and word counts, never the page text."""
    store = Store.open(workspace)
    links = sorted(store.links(open_only=True), key=lambda x: x["link_id"])   # page order
    pages = []
    for node in store.read_nodes():
        rows = store.db.execute("SELECT term, tf, in_title FROM page_terms WHERE node_id=? "
                                "ORDER BY term", (node.node_id,))
        pages.append({
            "url": node.node_key, "given": node.origin == "user",
            "terms": {r["term"]: [r["tf"], r["in_title"]] for r in rows},
            "links": [{
                "url": store.node(x["dst_id"]).node_key, "anchor": x["anchor"],
                "section": x["section"], "position": x["position"],
                "context_terms": " ".join(sorted(set(terms.tokenize(x["context"]))))}
                for x in links if x["src_id"] == node.node_id and x["kind"] == "links_to"]})
    case = {"goal": store.goal(), "useful": [], "pages": pages}
    store.close()
    (CASES / f"{name}.json").write_text(json.dumps(case, indent=1, sort_keys=True) + "\n")


def _node(store, url: str, **kwargs):
    kind = "web" if url.startswith("http") else "repo"
    root = urls.origin_of(url) if kind == "web" else url.split("/")[0]
    source = store.ensure_source(kind, root)
    return source, root, kind, store.ensure_node(url, source, "page", url, **kwargs)


def load(case: dict, folder: Path) -> Store:
    store = Store.open(folder)
    store.set_goal(case["goal"])
    read = {page["url"] for page in case["pages"]}
    for page in case["pages"]:
        origin = "user" if page["given"] else "link"
        node = _node(store, page["url"], origin=origin, status="approved")[3]
        targets = []
        for link in page["links"]:
            url = link["url"]
            kind = "web" if url.startswith("http") else "repo"
            root = urls.origin_of(url) if kind == "web" else url.split("/")[0]
            targets.append(Target(url, urls.source_id(kind, root), kind, root, "page", url,
                                  FoundLink(url, link["anchor"], link["section"],
                                            link["context_terms"], position=link["position"])))
        body = " ".join(t for t, (tf, _) in page["terms"].items() for _ in range(tf))
        headings = tuple(t for t, (_, title) in page["terms"].items() if title)
        store.save_page(node.node_id, Fetched(page["url"], page["url"]),
                        Document(markdown=body, body_without_links=body, headings=headings),
                        targets, complete=True)
    assert read
    return store


def evaluate(case: dict) -> dict | None:
    """Share of the first TOP links that are useful, for three orders."""
    with tempfile.TemporaryDirectory() as folder:
        store = load(case, Path(folder))
        ranked = [c.key for c in rank(store).candidates]
        store.close()
    eligible = set(ranked)
    useful = set(case["useful"]) & eligible
    if not useful:
        return None
    in_page_order = list(dict.fromkeys(
        x["url"] for page in case["pages"] for x in page["links"] if x["url"] in eligible))
    top = min(TOP, len(ranked))
    return {"eligible": len(ranked), "useful": len(useful),
            "score": sum(u in useful for u in ranked[:top]) / top,
            "page_order": sum(u in useful for u in in_page_order[:top]) / top,
            "random": len(useful) / len(ranked)}       # expected value, so nothing to seed


def main() -> None:
    if sys.argv[1:2] == ["--capture"]:
        capture(Path(sys.argv[2]).resolve(), sys.argv[3])
        return
    rows = {p.stem: evaluate(json.loads(p.read_text())) for p in sorted(CASES.glob("*.json"))}
    print(f"{'case':8}{'links':>7}{'useful':>8}{'score':>8}{'page':>8}{'random':>8}")
    for name, r in rows.items():
        print(f"{name:8}{r['eligible']:7}{r['useful']:8}{r['score']:8.2f}{r['page_order']:8.2f}"
              f"{r['random']:8.2f}" if r else f"{name:8}  no useful link marked")
    done = [r for r in rows.values() if r]
    means = {k: sum(r[k] for r in done) / len(done) for k in ("score", "page_order", "random")}
    print("mean" + " " * 19 + "".join(f"{means[k]:8.2f}" for k in means))
    print("The score beats both other orders on average."
          if means["score"] > max(means["page_order"], means["random"])
          else "The score does NOT beat both other orders on average.")


if __name__ == "__main__":
    main()
