"""Should we read more? Verdict, reasons and the stored assessment (LLD 10.4, 10.5)."""
import re
import unicodedata
from urllib.parse import urlsplit

from .. import urls
from ..config import Config
from ..fetchers.repo import parse_repo_url
from ..render.common import redact_text
from ..sanitize import clean_inline
from ..terms import tokenize
from .score import Candidate, rank, shortlist

GAIN_PAGES = 3
NOTES_TO_READ = 5
MAX_REASONS = 3

REASON_TEXT = {
    "no_links_left": "There is no unread link left to follow.",
    "only_weak_links": "Only weak links are left.",
    "goal_covered": "The pages read already cover the goal.",
    "little_new": "Recent pages added little that was new.",
    "goal_gaps": "Parts of the goal are not covered yet.",
    "new_material": "The unread links look likely to add something new.",
    "judged_enough": "Claude judged that the pages read are enough for the goal.",
}


def goal_words(goal: str) -> dict[str, str]:
    """Term -> the word as the user wrote it, in goal order. "retries" is stored as "retrie",
    which nobody should have to read."""
    words: dict[str, str] = {}
    for raw in re.findall(r"[^\W_][\w+#.-]*", unicodedata.normalize("NFKC", goal).lower()):
        for term in tokenize(raw):
            words.setdefault(term, raw.rstrip(".-"))
    return words


def decide(*, has_goal: bool, best: float | None, coverage: float | None, pages: int,
           gain: float | None, thresholds: dict) -> tuple[str, str]:
    """The first matching rule of LLD 10.4. ``best`` is None when no link is eligible."""
    if best is None:
        return "enough", "no_links_left"
    if best < thresholds["weak_score"]:
        return "enough", "only_weak_links"
    stale = gain is not None and gain < thresholds["gain"]
    if (has_goal and coverage >= thresholds["coverage"]
            and pages >= thresholds["coverage_pages"] and stale):
        return "enough", "goal_covered"
    if not has_goal and pages >= thresholds["little_new_pages"] and stale:
        return "enough", "little_new"
    if has_goal and coverage < 1:
        return "suggest", "goal_gaps"
    return "suggest", "new_material"


def reasons(candidate: Candidate, gaps: dict[str, str], read_hosts: set[str]) -> list[str]:
    """At most three sentences from fixed templates. No page text goes into them."""
    out = []
    named = [word for term, word in gaps.items() if term in candidate.matched]
    if named:
        out.append(f'Mentions "{" ".join(named)}", which your notes do not cover yet')
    if candidate.sources >= 2:
        out.append(f"Linked from {candidate.sources} pages you have read")
    if candidate.host and candidate.locality == "same_section":
        out.append(f"Same section of {candidate.host}")
    elif candidate.host and candidate.host not in read_hosts:
        out.append(f"New site: {candidate.host}")
    if urlsplit(candidate.url).path.lower().endswith(".pdf"):
        out.append("PDF")
    elif candidate.host and parse_repo_url(candidate.url):
        out.append("Code repository")
    if not candidate.robots_checked:
        return [*out[:MAX_REASONS - 1], "Robots rules not checked yet"]
    return out[:MAX_REASONS]


def assess(store, config: Config, limit: int = 20) -> dict:
    """Rank the unread links, decide, and store both. Makes no network request."""
    thresholds = config.thresholds
    goal = store.goal()
    words = goal_words(goal or "")
    goal_terms = list(words)
    pages = store.substantive_pages(int(thresholds["substantive_words"]))
    covered = store.prominent_terms(pages)
    gaps = {term: word for term, word in words.items() if term not in covered}
    missing = list(gaps.values())
    coverage = round(1 - len(gaps) / len(words), 4) if words else None
    recent = store.first_read_shares(pages)[-GAIN_PAGES:]
    gain = round(sum(recent) / len(recent), 4) if recent else None

    ranking = rank(store, config.weights)
    best = ranking.candidates[0].score if ranking.candidates else None
    verdict, code = decide(has_goal=bool(goal_terms), best=best, coverage=coverage,
                           pages=len(pages), gain=gain, thresholds=thresholds)
    chosen = shortlist(ranking.candidates, limit)
    read = store.read_nodes()
    read_hosts = {urls.host_of(n.fetch_ref) for n in read
                  if n.fetch_ref.startswith(("http://", "https://"))}
    why = [reasons(candidate, gaps, read_hosts) for candidate in chosen]
    inputs = {"coverage": coverage, "missing": missing, "gain": gain, "pages": len(pages),
              "best": best, "excluded": ranking.excluded}
    assessment_id, ids = store.save_assessment(
        verdict, code, inputs,
        [(c.node_id, c.score, c.parts, r) for c, r in zip(chosen, why, strict=True)])

    wanted = goal_terms or store.strongest_terms(12)
    notes = [{"id": node.node_id, "title": clean_inline(node.title or "", 120),
              "note": node.note_path}
             for node in map(store.node, store.pages_about(
                 wanted, [n.node_id for n in read], NOTES_TO_READ))]
    anchors: dict[str, str] = {}
    for link in store.links(open_only=True):
        anchors.setdefault(link["dst_id"], link["anchor"])
    return {
        "assessment_id": assessment_id, "goal": goal, "verdict": verdict, "reason_code": code,
        "reason": REASON_TEXT[code], "coverage": coverage, "missing": missing,
        "excluded": ranking.excluded, "eligible": len(ranking.candidates),
        "candidates": [
            {"suggestion_id": number, "id": c.node_id, "url": urls.redact_url(c.url),
             "anchor": clean_inline(redact_text(anchors.get(c.node_id, "")), 100),
             "score": c.score, "reasons": r}
            for number, c, r in zip(ids, chosen, why, strict=True)],
        "notes_to_read": notes,
    }
