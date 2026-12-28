"""Plain text: keep it and collect printed URLs."""
from ..model import Document, Fetched, FoundLink, Limits
from .common import decode, printed_urls, sentence_around


class TextExtractor:
    name = "text"

    def handles(self, mime: str, ref: str) -> bool:
        return mime.startswith("text/")

    def extract(self, fetched: Fetched, limits: Limits) -> Document:
        text = decode(fetched).strip()
        links, plain = [], []
        for line in text.split("\n"):
            for url in printed_urls(line):
                links.append(FoundLink(url=url, anchor=url[:200],
                                       context=sentence_around(line, url)))
            for url in printed_urls(line):
                line = line.replace(url, " ")
            plain.append(line)
        complete = len(links) <= limits.max_links_per_page
        fence = "~~~" if "```" in text else "```"
        while fence in text:
            fence += fence[0]
        return Document(
            markdown=f"{fence}text\n{text}\n{fence}" if text else "",
            body_without_links="\n".join(plain),
            links=tuple(links[:limits.max_links_per_page]), links_complete=complete,
            warnings=() if complete else ("links_cut",))
