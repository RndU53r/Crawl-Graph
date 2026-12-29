"""Shared by the renderers: safe writing, names and redaction."""
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import quote, urlsplit

from ..errors import LinkGraphError
from ..model import Node
from ..urls import redact_url

# Up to white space, a quote or the next Markdown link or address. "=" and "/" may lead into a
# nested address, which belongs to the one around it.
_PRINTED = re.compile(r"https?://(?:(?!\]\()(?!(?<![=/])https?://)[^\s<>\"])+", re.IGNORECASE)
_PARAMETER = re.compile(r"([?&#])([^=&#?/\s<>\"'`()\[\]]{1,60})=[^&#?\s<>\"'`()\[\]]+")


def redact_text(text: str) -> str:
    """Redact every URL written out inside a piece of text."""
    text = _PRINTED.sub(_redact_match, text)
    # Second pass: secrets in nested or oddly joined addresses.
    return _PARAMETER.sub(_redact_parameter, text)


def _redact_match(match: re.Match) -> str:
    """Give back punctuation that belongs to the sentence, not the address. Linear time."""
    url = match[0]
    spare = {")": url.count(")") - url.count("("), "]": url.count("]") - url.count("[")}
    end = len(url)
    while end:
        last = url[end - 1]
        if last in spare and spare[last] > 0:
            spare[last] -= 1
        elif last not in ".,;:'`":
            break
        end -= 1
    return redact_url(url[:end]) + url[end:]


def _redact_parameter(match: re.Match) -> str:
    probe = f"x:?{match[2]}="
    return match[1] if redact_url(probe) != probe else match[0]


def link_target(url: str) -> str:
    """A URL safe to place inside ``[label](...)``."""
    return quote(redact_url(url), safe=":/?#@!$&'*+,;=%-._~")


def slug(text: str, fallback: str = "page", limit: int = 60) -> str:
    ascii_text = text.encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")[:limit].strip("-") or fallback


def web_url(node: Node) -> str | None:
    """The address to show for a node, or None for local files."""
    if node.fetch_ref.lower().startswith(("http://", "https://")):
        return redact_url(node.fetch_ref)
    if node.node_key.startswith(("http://", "https://")):
        return redact_url(node.node_key)
    return None


def group_of(node: Node, source: dict) -> str:
    """Site, folder or repository name."""
    if source.get("kind") in ("folder", "repo"):
        name = source["root_ref"].rstrip("/").removesuffix(".git").rsplit("/", 1)[-1]
        return name.removeprefix("imported:") or "files"
    return urlsplit(node.node_key).hostname or "web"


def hidden_nodes(store, nodes: list[Node], include_private: bool) -> set[str]:
    """Private pages, and targets only they led to."""
    if include_private:
        return set()
    return {n.node_id for n in nodes if n.access == "private"} | store.private_only_targets()


def inside(root: Path, relative: str) -> Path:
    """``root/relative``, refusing anything that leaves the root, by name or through a link."""
    root = root.resolve()
    path = root / relative
    if path.is_symlink() or not path.parent.resolve().is_relative_to(root) \
            or ".." in Path(relative).parts or Path(relative).is_absolute():
        raise LinkGraphError("unsafe_workspace", f"Refusing to write outside the workspace: "
                                                 f"{relative}")
    return path


def write_atomic(path: Path, text: str) -> bool:
    """Replace ``path`` in one step. Unchanged content is not rewritten."""
    data = text.encode("utf-8", "replace")
    try:
        if path.read_bytes() == data:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return True
