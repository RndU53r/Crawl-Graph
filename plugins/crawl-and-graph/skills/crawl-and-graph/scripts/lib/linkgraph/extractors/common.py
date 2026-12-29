"""Helpers shared by extractors."""
import re

from ..model import Fetched

_URL = re.compile(r"https?://[^\s<>\"'`\\^{}|\[\]]+", re.IGNORECASE)


def decode(fetched: Fetched, fallback: str | None = None) -> str:
    """Header charset, then the document's own claim, then UTF-8 with replacement."""
    for name in (fetched.charset, fallback, "utf-8"):
        if name:
            try:
                return fetched.body.decode(name, "replace").lstrip("\ufeff")
            except (LookupError, ValueError):
                continue
    return fetched.body.decode("utf-8", "replace")


def printed_urls(text: str) -> list[str]:
    """URLs written out in running text, without trailing punctuation."""
    out = []
    for match in _URL.findall(text):
        url = match.rstrip(".,;:!?*_~")
        while url.endswith(")") and url.count("(") < url.count(")"):
            url = url[:-1].rstrip(".,;:")
        out.append(url)
    return out


def sentence_around(block: str, needle: str, limit: int = 300) -> str:
    block = " ".join(block.split())
    at = block.find(" ".join(needle.split())) if needle else -1
    if at < 0:
        return block[:limit]
    start = max(block.rfind(". ", 0, at), block.rfind("? ", 0, at), block.rfind("! ", 0, at))
    start = 0 if start < 0 else start + 2
    ends = [i for i in (block.find(c, at + len(needle)) for c in (". ", "? ", "! ")) if i >= 0]
    sentence = block[start:(min(ends) + 1 if ends else len(block))]
    if len(sentence) > limit:
        begin = max(0, at - start - limit // 2)
        sentence = sentence[begin:begin + limit]
    return sentence
