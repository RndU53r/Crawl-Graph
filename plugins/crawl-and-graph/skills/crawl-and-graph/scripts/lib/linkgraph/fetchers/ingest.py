"""Content Claude read another way. Opens no network connection."""
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from ..errors import LinkGraphError
from ..model import Fetched, FoundLink, Limits, SourceRef
from ..sanitize import clean_inline
from ..urls import normalize_url

_FIELDS = {"url", "title", "content", "content_type", "links", "links_complete", "access", "via"}
_TYPES = ("text/html", "text/markdown", "text/plain", "application/json")


def _bad(message: str) -> LinkGraphError:
    return LinkGraphError("invalid_payload", message)


@dataclass(frozen=True)
class Payload:
    url: str
    key: str
    title: str
    content: str
    content_type: str
    links: tuple[FoundLink, ...]
    links_complete: bool
    access: str
    via: str


def parse(data: object, limits: Limits) -> Payload:
    """Check an ingest payload against contracts/payloads.schema.json. Unknown fields are refused."""
    if not isinstance(data, dict):
        raise _bad("The payload must be a JSON object")
    unknown = set(data) - _FIELDS
    if unknown:
        raise _bad("Unknown field(s): " + ", ".join(sorted(clean_inline(k, 40) for k in unknown)))
    for name in ("url", "content", "content_type", "via"):
        if name not in data:
            raise _bad(f"Missing field: {name}")
    for name in ("url", "title", "content"):
        if name in data and not isinstance(data[name], str):
            raise _bad(f"'{name}' must be text")
    if data["content_type"] not in _TYPES:
        raise _bad("'content_type' must be one of " + ", ".join(_TYPES))
    if data["via"] not in ("browser", "ingest"):
        raise _bad("'via' must be browser or ingest")
    if data.get("access", "private") not in ("public", "private"):
        raise _bad("'access' must be public or private")
    if not isinstance(data.get("links_complete", False), bool):
        raise _bad("'links_complete' must be true or false")
    raw = data.get("links", [])
    if not isinstance(raw, list) or len(raw) > limits.max_links_per_page:
        raise _bad(f"'links' must be a list of at most {limits.max_links_per_page}")
    links = []
    for item in raw:
        if not isinstance(item, dict) or set(item) - {"url", "anchor"} \
                or not isinstance(item.get("url"), str) \
                or not isinstance(item.get("anchor", ""), str):
            raise _bad("Each link needs a text 'url' and may have a text 'anchor'")
        links.append(FoundLink(url=item["url"], anchor=clean_inline(item.get("anchor", ""))))
    if len(data["content"].encode("utf-8", "replace")) > limits.max_text_bytes:
        raise LinkGraphError("too_large", "The content is larger than the limit")
    try:
        key = normalize_url(data["url"])
    except ValueError as exc:
        raise _bad(f"'url' is not a usable web address: {exc}") from exc
    return Payload(
        url=data["url"].strip(), key=key, title=clean_inline(data.get("title", ""), 300),
        content=data["content"], content_type=data["content_type"], links=tuple(links),
        links_complete=data.get("links_complete", False), access=data.get("access", "private"),
        via=data["via"])


def read(path: Path, limits: Limits) -> Payload:
    """Load a payload file, bounded in size."""
    ceiling = 2 * limits.max_text_bytes
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise _bad("The ingest file must be a regular file")
            raw = handle.read(ceiling + 1)
    except OSError as exc:
        raise _bad("The ingest file cannot be read") from exc
    if len(raw) > ceiling:
        raise LinkGraphError("too_large", "The ingest file is larger than the limit")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise _bad("The ingest file is not valid JSON") from exc
    return parse(data, limits)


class IngestFetcher:
    name = "ingest"

    def __init__(self, payload: Payload):
        self.payload = payload

    def handles(self, ref: str) -> bool:
        return ref == self.payload.url

    def fetch(self, source: SourceRef, limits: Limits) -> Fetched:
        return Fetched(ref=self.payload.url, final_ref=self.payload.url,
                       mime=self.payload.content_type, charset="utf-8",
                       body=self.payload.content.encode("utf-8", "replace"), via=self.payload.via)
