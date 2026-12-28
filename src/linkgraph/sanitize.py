"""Make untrusted text safe to open as a note. Every view goes through here.

Obsidian and its plugins treat note text as instructions: wikilinks and embeds, comments, HTML,
images that phone home, and code that plugins execute.

These rules deliberately do **not** work out where code blocks or lists begin. A second Markdown
parser would disagree with Obsidian's somewhere, and that gap would be the bypass. Instead each
dangerous sequence is broken wherever it appears, with an invisible word joiner, so that text and
code still read the same. The result is idempotent, so views can safely apply it again.
"""
import html
import re
import unicodedata

FENCE_LANGUAGES = frozenset(["bash", "c", "c#", "cpp", "csharp", "css", "diff", "dockerfile", "go", "graphql", "html", "http", "ini", "java", "javascript", "js", "json", "jsonl", "jsx", "kotlin", "latex", "lua", "makefile", "markdown", "md", "nginx", "objc", "perl", "php", "plaintext", "powershell", "protobuf", "py", "python", "r", "rb", "ruby", "rust", "scala", "sh", "shell", "sql", "swift", "text", "toml", "ts", "tsx", "typescript", "txt", "xml", "yaml", "yml", "zsh"])
_JOINER = "\u2060"
_BIDI = "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
_CONTROL = re.compile(f"[\x00-\x08\x0b-\x1f\x7f-\x9f{_BIDI}\ud800-\udfff]")
_ALLOWED_SCHEMES = ("http", "https", "mailto")
_FENCE_RUN = re.compile(r"((?<!`)`{3,}(?!`)|(?<!~)~{3,}(?!~))(?!\u2060)(?=([^\n]*))")
_INLINE_QUERY = re.compile(r"`(\s*)(?=\$?=)")
_APP_SCHEME = re.compile(r"\b(obsidian|javascript|vbscript|file|data)(?=:\S)", re.IGNORECASE)
_DESTINATION = re.compile(r"\](\(|:)(?=([^\n]{0,400}))")
_IMAGE = re.compile(r"!\[((?:[^\[\]\\\n]|\\.)*)\]\((<[^>\n]*>|(?:[^()\s]|\([^()\s]*\))*)\)")
_HTML_START = re.compile(r"<(?=[A-Za-z!/?%])")


def strip_controls(text: str) -> str:
    return _CONTROL.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


def clean_inline(text: str, limit: int = 200) -> str:
    """One line of plain text for a title or an anchor."""
    return " ".join(strip_controls(text or "").split())[:limit]


def _scheme_allowed(rest: str, cut: bool = False) -> bool:
    """Judge a link destination as a renderer would see it, after entities and escapes."""
    decoded = re.sub(r"\\(?=[!-/:-@\[-`{-~])", "", html.unescape(rest))
    decoded = decoded.lstrip().lstrip("<")
    if not decoded or decoded[0] in ">\"'":     # nothing on this line, or a container marker
        return False
    if cut and not re.search(r"[/:)]", decoded):   # too long to judge, so refuse
        return False
    head = re.split(r"[/?#)>\"']", decoded, maxsplit=1)[0]
    if ":" not in head:
        return True
    scheme = "".join(head.split(":", 1)[0].split()).lower()
    return scheme in _ALLOWED_SCHEMES


def _fence_run(match: re.Match) -> str:
    """Leave a bare fence or a known language alone; otherwise spoil the whole info string."""
    info = match[2].strip().lower()
    return match[1] if not info or info in FENCE_LANGUAGES else match[1] + _JOINER


def _neutralise(text: str) -> str:
    text = _FENCE_RUN.sub(_fence_run, text)                   # plugin code-block languages
    text = _INLINE_QUERY.sub(lambda m: "`" + _JOINER + m[1], text)      # Dataview inline
    text = _IMAGE.sub(lambda m: f"[image: {m[1]}]({m[2]})", text)       # readable form
    text = text.replace("![", "!" + _JOINER + "[")            # any image or embed left over
    while "[[" in text:                                       # wikilinks
        text = text.replace("[[", "[" + _JOINER + "[")
    text = re.sub(r"%(?=%)", "%" + _JOINER, text)             # hidden comments, every pair
    text = _HTML_START.sub("<" + _JOINER, text)               # HTML, Templater, our markers
    text = _DESTINATION.sub(
        lambda m: m[0] if _scheme_allowed(m[2], len(m[2]) == 400) else "]" + _JOINER + m[1],
        text)
    return _APP_SCHEME.sub(lambda m: m[1] + _JOINER, text)


def neutralise_value(text: str) -> str:
    """For front matter: the raw line and the parsed property must both be inert."""
    return _neutralise(unicodedata.normalize("NFC", strip_controls(text)))


def escape_label(text: str, limit: int = 200) -> str:
    """Text safe to put inside ``[...]``, a wikilink alias or a list item."""
    text = clean_inline(unicodedata.normalize("NFC", text or ""), limit)
    for old in ("\\", "[", "]", "|", "`"):
        text = text.replace(old, "\\" + old)
    return _neutralise(text)


def _close_open_fence(text: str) -> str:
    """Cosmetic only: keep a truncated code block from swallowing what follows."""
    fence = None
    for line in text.split("\n"):
        found = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if not found:
            continue
        if fence is None:
            fence = found[1]
        elif found[1].startswith(fence) and not found[2].strip():
            fence = None
    return text if fence is None else f"{text}\n{fence}"


def safe_markdown(text: str) -> str:
    """Neutralise active content while keeping the text readable."""
    # Normalise first: nothing may change the text after it has been checked.
    text = unicodedata.normalize("NFC", strip_controls(text))
    return _close_open_fence(_neutralise(text))
