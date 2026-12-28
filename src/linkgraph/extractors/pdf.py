"""PDF text by page, plus link annotations and printed URLs."""
import io

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from ..errors import LinkGraphError
from ..model import Document, Fetched, FoundLink, Limits
from .common import printed_urls, sentence_around

_MAX_CHARS = 5_000_000


def _annotations(page) -> list[str]:
    urls = []
    for reference in page.get("/Annots") or []:
        item = reference.get_object()
        action = item.get("/A")
        if item.get("/Subtype") == "/Link" and action:
            uri = action.get_object().get("/URI")
            if uri:
                urls.append(str(uri))
    return urls


class PdfExtractor:
    name = "pdf"

    def handles(self, mime: str, ref: str) -> bool:
        return mime == "application/pdf"

    def extract(self, fetched: Fetched, limits: Limits) -> Document:
        try:
            reader = PdfReader(io.BytesIO(fetched.body))
            if reader.is_encrypted:
                raise LinkGraphError("parse_error", "This PDF is encrypted")
            count = len(reader.pages)
            info = reader.metadata
            title = str(info.title) if info and info.title else ""
        except LinkGraphError:
            raise
        except (PyPdfError, ValueError, KeyError, TypeError, OSError) as exc:
            raise LinkGraphError("parse_error", "This PDF cannot be read") from exc
        warnings = []
        if count > limits.max_pdf_pages:
            warnings.append("pages_cut")
        links, parts, words, size, used = [], [], 0, 0, min(count, limits.max_pdf_pages)
        for number in range(1, used + 1):
            try:
                page = reader.pages[number - 1]
                text = (page.extract_text() or "").strip()
                annotated = _annotations(page)
            except Exception as exc:  # noqa: BLE001 - one broken page must not lose the rest
                warnings.append(f"page_{number}_failed:{type(exc).__name__}")
                continue
            where = f"p. {number}"
            seen = set()
            for url in annotated + printed_urls(text):
                if url in seen or not url.lower().startswith(("http://", "https://")):
                    continue
                seen.add(url)
                links.append(FoundLink(url=url, anchor=url[:200], locator=where,
                                       context=sentence_around(text, url)))
            words += len(text.split())
            size += len(text)
            parts.append(f"<!-- page {number} -->\n\n{text}")
            if size > _MAX_CHARS:
                warnings.append("text_cut")
                break
        if used and words / used < 20:
            warnings.append("needs_ocr")
        complete = "pages_cut" not in warnings and "text_cut" not in warnings \
            and len(links) <= limits.max_links_per_page
        markdown = "\n\n".join(parts)
        plain = markdown
        for link in links:
            plain = plain.replace(link.url, " ")
        return Document(title=title or "", markdown=markdown, body_without_links=plain,
                        links=tuple(links[:limits.max_links_per_page]), links_complete=complete,
                        warnings=tuple(warnings))
