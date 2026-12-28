"""JSON and newline-delimited JSON: an outline and every URL with its path."""
import json

from ..errors import LinkGraphError
from ..model import Document, Fetched, FoundLink, Limits
from .common import decode

_PRETTY_LIMIT = 200 * 1024
_OUTLINE_LINES = 2000


def _walk(value, limits: Limits, links: list, words: list) -> bool:
    """Iterative, so deep nesting cannot overflow. Returns False when links were cut."""
    stack = [(value, "", "")]
    while stack:
        item, path, key = stack.pop()
        if isinstance(item, dict):
            words.extend(item)
            stack.extend((v, f"{path}.{k}" if path else k, k)
                         for k, v in reversed(list(item.items())))
        elif isinstance(item, list):
            stack.extend((v, f"{path}[{i}]", key)
                         for i, v in reversed(list(enumerate(item))))
        elif isinstance(item, str):
            if item.lower().startswith(("http://", "https://")) and not any(c.isspace()
                                                                           for c in item):
                if len(links) >= limits.max_json_links:
                    return False
                links.append(FoundLink(url=item, anchor=key[:200], locator=path[:200],
                                       position="data", context=path[:300]))
            else:
                words.append(item)
    return True


def _outline(value) -> str:
    out, stack = [], [(value, "(root)", 0)]
    while stack and len(out) < _OUTLINE_LINES:
        item, name, depth = stack.pop()
        pad = "  " * min(depth, 20)
        if isinstance(item, dict):
            out.append(f"{pad}{name[:80]}: object")
            stack.extend((v, k, depth + 1) for k, v in reversed(list(item.items())[:100]))
        elif isinstance(item, list):
            out.append(f"{pad}{name[:80]}: array of {len(item)}")
            stack.extend((v, f"[{i}]", depth + 1)
                         for i, v in reversed(list(enumerate(item[:3]))))
        else:
            out.append(f"{pad}{name[:80]}: {type(item).__name__}")
    if stack:
        out.append("…")
    return "\n".join(out)


class JsonExtractor:
    name = "json"

    def handles(self, mime: str, ref: str) -> bool:
        return mime in ("application/json", "application/x-ndjson") or mime.endswith("+json")

    def extract(self, fetched: Fetched, limits: Limits) -> Document:
        text = decode(fetched)
        try:
            if mime_is_lines(fetched):
                value = [json.loads(line) for line in text.split("\n") if line.strip()]
            else:
                value = json.loads(text)
            links: list[FoundLink] = []
            words: list[str] = []
            complete = _walk(value, limits, links, words)
            if len(fetched.body) <= _PRETTY_LIMIT:
                shown = json.dumps(value, indent=2, ensure_ascii=False)
            else:
                shown = _outline(value)
        except (ValueError, RecursionError) as exc:
            raise LinkGraphError("parse_error", "This is not valid JSON, or nests too deeply") \
                from exc
        # A string inside JSON could hold a fence; indent it so it cannot close ours.
        shown = shown.replace("```", "'''")
        language = "json" if len(fetched.body) <= _PRETTY_LIMIT else "text"
        return Document(
            markdown=f"```{language}\n{shown}\n```", body_without_links=" ".join(words),
            links=tuple(links), links_complete=complete,
            warnings=() if complete else ("links_cut",))


def mime_is_lines(fetched: Fetched) -> bool:
    return fetched.mime == "application/x-ndjson" or \
        fetched.final_ref.lower().endswith((".jsonl", ".ndjson"))
