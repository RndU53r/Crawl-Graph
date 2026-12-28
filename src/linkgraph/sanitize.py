"""Make untrusted text safe to open as a note. Every view goes through here.

Obsidian and its plugins treat note text as instructions: wikilinks and embeds, comments, HTML,
images that phone home, and code blocks or inline code that plugins execute.
"""
import re
import unicodedata

FENCE_LANGUAGES = frozenset("""bash c c# cpp csharp css diff dockerfile go graphql html http ini
java javascript js json jsonl jsx kotlin latex lua makefile markdown md nginx objc perl php
plaintext powershell protobuf py python r rb ruby rust scala sh shell sql swift text toml ts tsx
typescript txt xml yaml yml zsh""".split())
_BIDI = "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
_CONTROL = re.compile(f"[\x00-\x08\x0b-\x1f\x7f-\x9f{_BIDI}\ud800-\udfff]")
_FENCE = re.compile(r"^([ \t>]*)(`{3,}|~{3,})(.*)$")
_INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`)((?:(?!\1(?!`)).)+?)\1(?!`)")
_MARKER = re.compile(r"<!--(\s*)linkgraph:", re.IGNORECASE)
_LINK = re.compile(r"(!?)\[((?:[^\[\]]|\\.|\[[^\]]*\])*)\]\(\s*(<[^>]*>|(?:[^()\s]|\([^()\s]*\))*)"
                   r"(\s+\"[^\"]*\"|\s+'[^']*')?\s*\)")
_REFERENCE = re.compile(r"^(\s{0,3}\[[^\]]+\]:\s*)<?([A-Za-z][A-Za-z0-9+.-]*):(\S*)")
_WORD_JOINER = "\u2060"


def strip_controls(text: str) -> str:
    return _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def clean_inline(text: str, limit: int = 200) -> str:
    """One line of plain text for a title or an anchor."""
    return " ".join(strip_controls(text or "").split())[:limit]


def escape_label(text: str, limit: int = 200) -> str:
    """Text safe to put inside ``[...]``, a wikilink alias or a list item."""
    text = clean_inline(text, limit)
    for old, new in (("\\", "\\\\"), ("[", "\\["), ("]", "\\]"), ("|", "\\|"), ("<", "&lt;"),
                     ("`", "\\`"), ("%%", "\\%\\%")):
        text = text.replace(old, new)
    return text


def _safe_url(url: str) -> bool:
    scheme = re.match(r"\s*<?\s*([A-Za-z][A-Za-z0-9+.-]*):", url)
    return scheme is None or scheme[1].lower() in ("http", "https", "mailto")


def _rewrite_link(match: re.Match) -> str:
    bang, label, url = match[1], match[2], match[3]
    if not _safe_url(url):
        return label
    if bang:  # an image would be downloaded the moment the note is opened
        return f"[image: {label}]({url})"
    return match[0]


def _prose(text: str) -> str:
    text = _LINK.sub(_rewrite_link, text)
    # Twice: an image inside a link becomes visible only after the first pass.
    text = _LINK.sub(_rewrite_link, text)
    text = text.replace("![", "[")
    reference = _REFERENCE.match(text)
    if reference and reference[2].lower() not in ("http", "https", "mailto"):
        text = f"{reference[1]}#"
    while "[[" in text:
        text = text.replace("[[", "\\[\\[")
    text = text.replace("%%", "\\%\\%")
    return text.replace("<", "&lt;")


def _code_span(match: re.Match) -> str:
    ticks, body = match[1], match[2]
    if body.lstrip().startswith(("=", "$=")):          # Dataview inline queries
        body = _WORD_JOINER + body
    return f"{ticks}{body}{ticks}"


def _line(line: str) -> str:
    parts, last = [], 0
    for match in _INLINE_CODE.finditer(line):
        parts.append(_prose(line[last:match.start()]))
        parts.append(_code_span(match))
        last = match.end()
    parts.append(_prose(line[last:]))
    return "".join(parts)


def safe_markdown(text: str) -> str:
    """Neutralise active content while keeping the text readable."""
    text = strip_controls(text)
    text = _MARKER.sub(lambda m: f"<!-{_WORD_JOINER}-{m[1]}linkgraph:", text)
    text = text.replace("<%", f"<{_WORD_JOINER}%")         # Templater, also inside code
    out, fence = [], None
    for line in text.split("\n"):
        found = _FENCE.match(line)
        if fence:
            out.append(line)
            if found and found[2][0] == fence[0] and len(found[2]) >= len(fence) \
                    and not found[3].strip():
                fence = None
        elif found and not (found[2][0] == "`" and "`" in found[3]):
            fence = found[2]
            language = found[3].strip().split(" ")[0].lower()
            out.append(f"{found[1]}{found[2]}{language if language in FENCE_LANGUAGES else ''}")
        else:
            out.append(_line(line))
    if fence:
        out.append(fence)                  # never leave a block open over our own markers
    return unicodedata.normalize("NFC", "\n".join(out))
