"""Run one extraction in a child process, so a hostile document cannot hang or exhaust us.

Protocol: one JSON header line and the raw body on stdin; one JSON object on stdout.
"""
import json
import re
import subprocess
import sys
from dataclasses import asdict, replace
from pathlib import Path

from . import registry
from .errors import LinkGraphError
from .model import Document, Fetched, FoundLink, Limits
from .sanitize import clean_inline, safe_markdown

_PAGE_MARKER = re.compile("^<\u2060!-- page (\\d+) -->$", re.MULTILINE)
_BOOT = "import sys; sys.path.insert(0, sys.argv[1]); from linkgraph.worker import child; child()"


def extract_here(fetched: Fetched, limits: Limits) -> Document:
    """Pick an extractor and sanitise its result. Every extractor's output passes through."""
    for name in registry.names("extractor"):
        extractor = registry.create("extractor", name)
        if extractor.handles(fetched.mime, fetched.final_ref):
            document = extractor.extract(fetched, limits)
            markdown = safe_markdown(document.markdown)
            if name == "pdf":   # our own page markers; a bare comment is inert either way
                markdown = _PAGE_MARKER.sub(r"<!-- page \1 -->", markdown)
            return replace(
                document, markdown=markdown, title=clean_inline(document.title, 300),
                description=clean_inline(document.description, 500),
                headings=tuple(clean_inline(h) for h in document.headings),
                links=tuple(replace(link, anchor=clean_inline(link.anchor),
                                    section=clean_inline(link.section),
                                    context=clean_inline(link.context, 300))
                            for link in document.links))
    raise LinkGraphError("unsupported_type", f"No reader for {fetched.mime}")


def extract(fetched: Fetched, limits: Limits) -> Document:
    """Extract in a child process with a time limit."""
    header = {k: v for k, v in asdict(fetched).items() if k != "body"}
    message = json.dumps({"fetched": header, "limits": asdict(limits)}).encode() + b"\n" \
        + fetched.body
    package_parent = str(Path(__file__).resolve().parent.parent)
    flags = ["-I", "-B"] if sys.dont_write_bytecode else ["-I"]
    try:
        done = subprocess.run([sys.executable, *flags, "-c", _BOOT, package_parent], input=message,
                              capture_output=True, timeout=limits.extract_timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise LinkGraphError("parse_error", "Reading the document took too long") from exc
    try:
        reply = json.loads(done.stdout)
        if "error" in reply:
            raise LinkGraphError(*reply["error"])
        data = reply["document"]
        data["links"] = tuple(FoundLink(**link) for link in data["links"])
        data["headings"] = tuple(data["headings"])
        data["warnings"] = tuple(data["warnings"])
        return Document(**data)
    except (ValueError, KeyError, TypeError) as exc:
        raise LinkGraphError("parse_error", "The document could not be processed") from exc


def _limit_resources(limits: Limits) -> None:
    try:
        import resource
    except ImportError:
        return
    seconds = int(limits.extract_timeout) + 1
    wanted = [(resource.RLIMIT_CPU, seconds)]
    if sys.platform == "linux":          # macOS rejects address-space limits
        wanted.append((resource.RLIMIT_AS, limits.extract_memory_bytes))
    for kind, value in wanted:
        try:
            resource.setrlimit(kind, (value, value))
        except (ValueError, OSError):
            pass


def child() -> None:
    header = json.loads(sys.stdin.buffer.readline())
    limits = Limits(**header["limits"])
    _limit_resources(limits)
    data = header["fetched"]
    data["redirects"] = tuple(data["redirects"])
    data["warnings"] = tuple(data["warnings"])
    fetched = Fetched(body=sys.stdin.buffer.read(), **data)
    try:
        reply = {"document": asdict(extract_here(fetched, limits))}
    except LinkGraphError as exc:
        reply = {"error": [exc.code, exc.message]}
    except (MemoryError, RecursionError):
        reply = {"error": ["parse_error", "The document needs too much memory or nesting"]}
    sys.stdout.write(json.dumps(reply))
