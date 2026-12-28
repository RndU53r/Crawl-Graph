"""Check and store Claude's answer to "do we need more pages?" (LLD 10.6).

A judgement reorders suggestions and may change the verdict. It never approves or
fetches anything.
"""
import json
import os
import stat
from pathlib import Path

from ..errors import LinkGraphError
from ..sanitize import clean_inline

MAX_BYTES = 256 * 1024
MAX_MISSING, MAX_RATINGS, MAX_TEXT = 10, 50, 200
_FIELDS = ("assessment_id", "decision", "missing", "ratings")


def _bad(message: str) -> LinkGraphError:
    return LinkGraphError("invalid_payload", message)


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and -2**62 < value < 2**62


def _text(value) -> bool:
    return isinstance(value, str) and len(value) <= MAX_TEXT


def parse(data: object) -> dict:
    """Check a judgement against contracts/payloads.schema.json, naming the first problem."""
    if not isinstance(data, dict):
        raise _bad("The judgement must be a JSON object")
    unknown = set(data) - set(_FIELDS)
    if unknown:
        raise _bad("Unknown field(s): " + ", ".join(sorted(clean_inline(k, 40) for k in unknown)))
    for name in _FIELDS:
        if name not in data:
            raise _bad(f"Missing field: {name}")
    if not _whole(data["assessment_id"]):
        raise _bad("'assessment_id' must be a whole number")
    if data["decision"] not in ("enough", "suggest_more"):
        raise _bad("'decision' must be enough or suggest_more")
    missing = data["missing"]
    if not isinstance(missing, list) or len(missing) > MAX_MISSING or not all(map(_text, missing)):
        raise _bad(f"'missing' must be at most {MAX_MISSING} texts of up to {MAX_TEXT} characters")
    ratings = data["ratings"]
    if not isinstance(ratings, list) or len(ratings) > MAX_RATINGS:
        raise _bad(f"'ratings' must be a list of at most {MAX_RATINGS}")
    for item in ratings:
        if not (isinstance(item, dict) and set(item) == {"suggestion_id", "rating", "reason"}
                and _whole(item["suggestion_id"]) and _whole(item["rating"])
                and 0 <= item["rating"] <= 5 and _text(item["reason"])):
            raise _bad("Each rating needs 'suggestion_id', 'rating' from 0 to 5 and a 'reason' "
                       f"of up to {MAX_TEXT} characters")
    if len({item["suggestion_id"] for item in ratings}) != len(ratings):
        raise _bad("A suggestion is rated twice")
    if data["decision"] == "suggest_more":
        if not any(topic.strip() for topic in missing):
            raise _bad("'suggest_more' needs at least one missing topic")
        if not any(item["rating"] >= 3 for item in ratings):
            raise _bad("'suggest_more' needs at least one rating of 3 or more")
    return data


def read(path: Path) -> dict:
    """Load a judgement file, bounded in size."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise _bad("The judgement file must be a regular file")
            raw = handle.read(MAX_BYTES + 1)
    except OSError as exc:
        raise _bad("The judgement file cannot be read") from exc
    if len(raw) > MAX_BYTES:
        raise LinkGraphError("too_large", "The judgement file is larger than the limit")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise _bad("The judgement file is not valid JSON") from exc
    return parse(data)


def apply(store, judgement: dict) -> dict:
    """Store a checked judgement and return the reordered list."""
    assessment_id = judgement["assessment_id"]
    assessment = store.assessment(assessment_id)
    if assessment is None:
        raise _bad(f"There is no assessment {assessment_id}")
    known = {row["suggestion_id"] for row in store.suggestions(assessment_id)}
    strangers = [r["suggestion_id"] for r in judgement["ratings"] if r["suggestion_id"] not in known]
    if strangers:
        raise _bad(f"Assessment {assessment_id} has no suggestion "
                   + ", ".join(map(str, strangers[:5])))
    if judgement["decision"] == "enough":
        verdict, code = "enough", "judged_enough"
    else:
        verdict, code = "suggest", "goal_gaps"
    store.save_judgement(assessment_id, judgement, verdict, code)
    rows = sorted(store.suggestions(assessment_id), key=lambda r: (
        -(r["rating"] if r["rating"] is not None else -1), -r["score"], r["rank"]))
    return {"assessment_id": assessment_id, "verdict": verdict, "reason_code": code,
            "missing": [clean_inline(t, MAX_TEXT) for t in judgement["missing"]],
            "ranked": [{"suggestion_id": r["suggestion_id"], "id": r["node_id"],
                        "rating": r["rating"], "score": r["score"]} for r in rows]}
