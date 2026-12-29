"""Web pages over the guarded client."""
from urllib.parse import urlsplit

from ..errors import LinkGraphError
from ..model import Fetched, Limits, SourceRef
from ..net.client import Client
from ..net.robots import HostPacer, Robots
from ..urls import normalize_url, origin_of

_ACCEPTED = ("text/", "application/json", "application/pdf", "application/xhtml+xml",
             "application/x-ndjson", "application/xml")


def sniff(declared: str, body: bytes, path: str) -> tuple[str, bool]:
    """The type to treat the body as, and whether it contradicts the header."""
    start = body[:512].lstrip().lower()
    found = None
    if body.startswith(b"%PDF-"):
        found = "application/pdf"
    elif start.startswith((b"<!doctype html", b"<html")):
        found = "text/html"
    elif declared in ("", "application/octet-stream") and start.startswith((b"{", b"[")):
        found = "application/json"
    path = path.lower()
    if declared in ("text/plain", "", "application/octet-stream") and not found:
        if path.endswith((".md", ".mdx")):
            return "text/markdown", False
        if path.endswith(".json"):
            return "application/json", False
    if found is None:
        return declared or "application/octet-stream", False
    mismatch = declared not in ("", found, "application/octet-stream", "application/xhtml+xml")
    return found, mismatch


class WebFetcher:
    name = "web"

    def __init__(self, client: Client, robots: Robots, pacer: HostPacer,
                 ignore_robots: frozenset[str] = frozenset()):
        self.client = client
        self.robots = robots
        self.pacer = pacer
        self.ignore_robots = ignore_robots      # node ids the user insisted on

    def handles(self, ref: str) -> bool:
        return ref.lower().startswith(("http://", "https://"))

    def fetch(self, source: SourceRef, limits: Limits) -> Fetched:
        url = source.ref
        try:
            normalize_url(url)
        except ValueError as exc:
            raise LinkGraphError("parse_error", f"Not a usable URL: {exc}") from exc
        warnings: list[str] = []
        delay = [limits.host_delay]

        def before_hop(hop: str) -> None:
            try:
                delay[0] = max(delay[0], self.robots.check(hop))
            except LinkGraphError as exc:
                if exc.code != "robots_blocked" or source.node_id not in self.ignore_robots \
                        or hop != url:
                    raise
                warnings.append("robots_overridden")

        headers = {}
        if source.etag:
            headers["If-None-Match"] = source.etag
        if source.last_modified:
            headers["If-Modified-Since"] = source.last_modified
        with self.pacer.turn(origin_of(normalize_url(url))) as pause:
            try:
                reply = self.client.get(
                    url, headers=headers, before_hop=before_hop,
                    max_bytes=lambda u: limits.max_pdf_bytes
                    if urlsplit(u).path.lower().endswith(".pdf") else limits.max_text_bytes)
            finally:
                pause[0] = delay[0]
        return self._result(source, reply, limits, warnings)

    def _result(self, source, reply, limits, warnings) -> Fetched:
        status = reply.status
        if status == 304:
            return Fetched(source.ref, reply.final_url, reply.redirects, 304, not_modified=True)
        if status == 401:
            raise LinkGraphError("http_401", "The page needs a sign-in")
        if status == 403:
            raise LinkGraphError("forbidden", "The site refuses this request")
        if status == 404:
            raise LinkGraphError("not_found", "The page does not exist")
        if 400 <= status < 500:
            raise LinkGraphError("http_4xx", f"The site answered {status}")
        if status >= 500:
            raise LinkGraphError("http_5xx", f"The site answered {status}", True)
        if not 200 <= status < 300:
            raise LinkGraphError("connection_error", f"Unexpected answer {status}")

        kind, _, parameters = reply.headers.get("content-type", "").partition(";")
        charset = None
        for item in parameters.split(";"):
            name, _, value = item.strip().partition("=")
            if name.lower() == "charset":
                charset = value.strip("\"' ") or None
        mime, mismatch = sniff(kind.strip().lower(), reply.body, urlsplit(reply.final_url).path)
        if mismatch:
            warnings.append("type_mismatch")
        if not mime.startswith(_ACCEPTED) and not mime.endswith(("+json", "+xml")):
            raise LinkGraphError("unsupported_type", f"Pages of type {mime[:60]} are not read")
        body, truncated = reply.body, reply.truncated
        if mime == "application/pdf" and truncated:
            raise LinkGraphError("too_large", "The PDF is larger than the limit")
        if mime != "application/pdf" and len(body) > limits.max_text_bytes:
            body, truncated = body[:limits.max_text_bytes], True
        if truncated:
            warnings.append("truncated")
        if reply.final_url.lower().startswith("http://"):
            warnings.append("not_encrypted")
        return Fetched(
            ref=source.ref, final_ref=reply.final_url, redirects=reply.redirects, status=status,
            mime=mime, charset=charset, body=body, etag=reply.headers.get("etag"),
            last_modified=reply.headers.get("last-modified"), truncated=truncated,
            warnings=tuple(warnings) + reply.warnings)
