"""HTML to Markdown, with every link and where on the page it sits."""
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag
from bs4.element import Comment, Declaration, Doctype, NavigableString, ProcessingInstruction
from markdownify import MarkdownConverter

from ..model import Document, Fetched, FoundLink, Limits
from .common import decode, sentence_around

_HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")
_BLOCKS = ("p", "li", "td", "th", "dd", "dt", "blockquote", "figcaption", "div", "section",
           "article", *_HEADINGS)
_CHROME = ("nav", "header", "footer", "aside", "form", "script", "style", "noscript")
_NEVER = ("script", "style", "noscript", "template", "iframe", "object", "embed", "svg")
_MAX_DEPTH = 150


class _Converter(MarkdownConverter):
    def convert_img(self, el, text, parent_tags):
        alt = " ".join((el.get("alt") or "").split())
        source = (el.get("src") or "").strip()
        if not source or source.lower().startswith("data:"):
            return f"[image: {alt}]" if alt else ""
        return f"[image: {alt}]({source.replace(' ', '%20')})"


def _language(el: Tag) -> str:
    for node in (el, el.find("code")):
        for name in (node.get("class") or []) if node else []:
            if name.startswith(("language-", "lang-")):
                return name.split("-", 1)[1]
    return ""


def _position(anchor: Tag) -> str:
    listed = False
    for parent in anchor.parents:
        if parent.name in ("nav", "header") or parent.get("role") == "navigation":
            return "nav"
        if parent.name == "footer":
            return "footer"
        if parent.name == "aside":
            return "aside"
        listed = listed or parent.name in ("li", "table")
    return "list" if listed else "body"


def _resolve(base: str, href: str) -> str | None:
    href = href.strip()
    if not href or href.startswith("#"):
        return None
    try:
        joined = urljoin(base, href) if base.startswith(("http://", "https://")) else href
    except ValueError:
        return None
    if re.match(r"(javascript|mailto|tel|data|vbscript|file):", joined, re.IGNORECASE):
        return None
    return joined


def _plain(element: Tag) -> str:
    return re.sub(r"\s+([.,;:!?)])", r"\1", " ".join(element.get_text(" ").split()))


def _text_of_block(anchor: Tag) -> str:
    block = anchor.find_parent(_BLOCKS)
    return _plain(block if block else anchor)[:5000]


def _links(soup: BeautifulSoup, base: str, limit: int) -> tuple[list[FoundLink], bool]:
    found, section = [], ""
    for element in soup.descendants:
        if not isinstance(element, Tag):
            continue
        if element.name in _HEADINGS:
            section = element.get_text(" ", strip=True)[:200]
        if element.name != "a" or not element.has_attr("href"):
            continue
        url = _resolve(base, element["href"])
        if url is None:
            continue
        if len(found) >= limit:
            return found, False
        anchor = _plain(element) or element.get("title", "") or \
            " ".join(img.get("alt", "") for img in element.find_all("img"))
        rel = element.get("rel") or []
        found.append(FoundLink(
            url=url, anchor=anchor[:200], section=section,
            context=sentence_around(_text_of_block(element), anchor),
            position=_position(element), nofollow="nofollow" in rel))
    return found, True


def _flatten_deep_nesting(soup: BeautifulSoup) -> bool:
    """Very deep trees would overflow the converter's recursion."""
    deep, stack = [], [(soup, 0)]
    while stack:
        node, depth = stack.pop()
        for child in node.children:
            if isinstance(child, Tag):
                if depth >= _MAX_DEPTH:
                    deep.append(child)
                else:
                    stack.append((child, depth + 1))
    for node in deep:
        node.replace_with(NavigableString(" ".join(node.stripped_strings)))
    return bool(deep)


class HtmlExtractor:
    name = "html"

    def handles(self, mime: str, ref: str) -> bool:
        return mime in ("text/html", "application/xhtml+xml")

    def extract(self, fetched: Fetched, limits: Limits) -> Document:
        head = fetched.body[:4096].decode("ascii", "replace")
        declared = re.search(r"<meta[^>]+charset=[\"']?\s*([A-Za-z0-9_.:-]+)", head, re.IGNORECASE)
        soup = BeautifulSoup(decode(fetched, declared[1] if declared else None), "html.parser")
        for node in soup.find_all(string=lambda s: isinstance(
                s, (Comment, Doctype, Declaration, ProcessingInstruction))):
            node.extract()
        warnings = []
        if _flatten_deep_nesting(soup):
            warnings.append("deep_nesting_flattened")
        title = soup.title.get_text(strip=True) if soup.title else ""
        meta = soup.find("meta", attrs={"name": re.compile("^description$", re.IGNORECASE)})
        canonical = soup.find("link", rel="canonical")
        base_tag = soup.find("base", href=True)
        base = fetched.final_ref
        if base_tag:
            base = _resolve(base, base_tag["href"]) or base
        links, complete = _links(soup, base, limits.max_links_per_page)
        if not complete:
            warnings.append("links_cut")
        if soup.find("input", attrs={"type": re.compile("^password$", re.IGNORECASE)}):
            warnings.append("password_field")
        if soup.find("script"):
            warnings.append("has_script")
        for node in soup.find_all(_NEVER):
            node.decompose()

        body = soup.body or soup
        total = len(body.get_text(" ", strip=True).split())
        main = soup.find("article") or soup.find("main")
        if main and total and len(main.get_text(" ", strip=True).split()) >= 0.4 * total:
            body = main
        else:
            for node in body.find_all(_CHROME):
                node.decompose()
        # Resolve addresses in what we keep, so the note works away from the site.
        for tag, attribute in (("a", "href"), ("img", "src")):
            for node in body.find_all(tag):
                if node.get(attribute):
                    target = _resolve(base, node[attribute])
                    if target:
                        node[attribute] = target
                    elif not node[attribute].startswith("#"):
                        del node[attribute]
        headings = tuple(h.get_text(" ", strip=True)[:200] for h in body.find_all(_HEADINGS))
        converter = _Converter(heading_style="ATX", bullets="-", code_language_callback=_language)
        markdown = re.sub(r"\n{3,}", "\n\n", converter.convert_soup(body)).strip()
        for anchor in body.find_all("a"):
            anchor.decompose()
        return Document(
            title=title or (headings[0] if headings else ""),
            description=(meta.get("content") or "").strip() if meta else "",
            markdown=markdown, body_without_links=body.get_text(" ", strip=True),
            headings=headings, links=tuple(links), links_complete=complete,
            canonical=_resolve(base, canonical["href"])
            if canonical and canonical.get("href") else None,
            warnings=tuple(warnings))
