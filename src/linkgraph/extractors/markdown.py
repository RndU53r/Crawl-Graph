"""Markdown: keep the text, collect the links."""
import re
from urllib.parse import unquote, urljoin

from ..model import Document, Fetched, FoundLink, Limits
from .common import decode, printed_urls, sentence_around

_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
_INLINE_CODE = re.compile(r"(`+)(?:(?!\1).)+\1")
_LINK = re.compile(r"!?\[((?:[^\[\]]|\[[^\]]*\])*)\]\(\s*(<[^>]*>|(?:[^()\s]|\([^()\s]*\))+)"
                   r"(?:\s+[\"'][^\"']*[\"'])?\s*\)")
_WIKI = re.compile(r"!?\[\[([^\]|#^\n]+)(?:[#^][^\]|\n]*)?(?:\|([^\]\n]*))?\]\]")
_REF_DEF = re.compile(r"^\s{0,3}\[([^\]]+)\]:\s*<?([^\s>]+)>?")
_REF_USE = re.compile(r"\[([^\[\]]+)\]\[([^\[\]]*)\]")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_LIST = re.compile(r"^\s*([-*+]|\d+[.)])\s|^\s*\|")


class MarkdownExtractor:
    name = "markdown"

    def handles(self, mime: str, ref: str) -> bool:
        return mime == "text/markdown"

    def extract(self, fetched: Fetched, limits: Limits) -> Document:
        text = decode(fetched).replace("\r\n", "\n")
        lines, fence = [], None
        for line in text.split("\n"):
            found = _FENCE.match(line)
            if fence:
                if found and found[1].startswith(fence):
                    fence = None
                continue
            if found:
                fence = found[1]
                continue
            lines.append(_INLINE_CODE.sub(" ", line))
        definitions = {m[1].lower(): m[2] for m in map(_REF_DEF.match, lines) if m}
        links, headings, section, plain = [], [], "", []
        for line in lines:
            heading = _HEADING.match(line)
            if heading:
                section = _LINK.sub(r"\1", heading[1])[:200]
                headings.append(section)
            if _REF_DEF.match(line):
                continue
            position = "list" if _LIST.match(line) else "body"

            def add(url, anchor, line=line, section=section, position=position):
                url = url.strip("<>")
                if not url or url.startswith("#") or \
                        re.match(r"(javascript|data|mailto|tel|file):", url, re.IGNORECASE):
                    return ""
                if not url.startswith("wikilink:") and \
                        fetched.final_ref.startswith(("http://", "https://")):
                    try:
                        url = urljoin(fetched.final_ref, url)
                    except ValueError:
                        return ""
                readable = _LINK.sub(r"\1", line)
                links.append(FoundLink(url=url, anchor=anchor[:200], section=section,
                                       context=sentence_around(readable, anchor),
                                       position=position))
                return ""

            rest = _LINK.sub(lambda m: add(m[2], m[1]) or " ", line)
            rest = _WIKI.sub(lambda m: add("wikilink:" + unquote(m[1].strip()),
                                           m[2] or m[1]) or " ", rest)
            rest = _REF_USE.sub(
                lambda m: add(definitions.get((m[2] or m[1]).lower(), ""), m[1]) or " ", rest)
            for url in printed_urls(rest):
                add(url, url)
                rest = rest.replace(url, " ")
            plain.append(rest)
        title = headings[0] if headings else ""
        complete = len(links) <= limits.max_links_per_page
        return Document(
            title=title, markdown=text.strip(), body_without_links="\n".join(plain),
            headings=tuple(headings), links=tuple(links[:limits.max_links_per_page]),
            links_complete=complete, warnings=() if complete else ("links_cut",))
