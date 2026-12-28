import pytest
from pdfmaker import pdf

from linkgraph.errors import LinkGraphError
from linkgraph.model import Fetched, Limits
from linkgraph.worker import extract_here


def run(body, limits=None):
    return extract_here(Fetched("u", "u", body=body, mime="application/pdf"), limits or Limits())


def test_annotation_and_printed_links_have_page_numbers():
    words = "word " * 25
    document = run(pdf([words + "see https://e.org/printed.", words],
                       {1: "https://e.org/annotated"}))
    assert [(x.url, x.locator) for x in document.links] == [
        ("https://e.org/printed", "p. 1"), ("https://e.org/annotated", "p. 2")]
    assert "<!-- page 2 -->" in document.markdown and "needs_ocr" not in document.warnings


def test_scanned_pdf_needs_ocr():
    assert "needs_ocr" in run(pdf([""])).warnings


def test_page_limit_is_reported():
    document = run(pdf(["a", "b", "c"]), Limits(max_pdf_pages=2))
    assert "pages_cut" in document.warnings and not document.links_complete


@pytest.mark.parametrize("body", [pdf(["x"], password="s"), b"%PDF-1.7 garbage"])
def test_unreadable_pdf(body):
    with pytest.raises(LinkGraphError) as caught:
        run(body)
    assert caught.value.code == "parse_error"
