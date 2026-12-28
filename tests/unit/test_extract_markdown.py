import pytest

from linkgraph.model import Fetched, Limits
from linkgraph.sanitize import safe_markdown
from linkgraph.worker import extract_here

SOURCE = b"""# Title
See [docs](docs/a.md "t") and <https://e.org/auto>. Also [ref][r] and [[Other Note|alias]].
- [list](https://e.org/l)
`[not](https://e.org/code)`
```
[nor](https://e.org/fence)
```
[r]: https://e.org/ref
"""


def test_links_are_collected_outside_code():
    document = extract_here(Fetched("f", "file:s/x.md", body=SOURCE, mime="text/markdown"),
                            Limits())
    urls = [x.url for x in document.links]
    assert sorted(urls) == sorted(["docs/a.md", "https://e.org/auto", "https://e.org/ref",
                                   "wikilink:Other Note", "https://e.org/l"])
    assert document.title == "Title"
    assert {x.url: x.position for x in document.links}["https://e.org/l"] == "list"


@pytest.mark.parametrize("hostile,forbidden", [
    ("![x](https://track.example/p.gif)", "!["),
    ("[![x](https://track.example/p.gif)](https://e.com)", "!["),
    ("![[secret]]", "[["), ("![a][ref]", "!["),
    ("[x](javascript:alert(1))", "javascript:"),
    ("[x](obsidian://open?vault=a)", "obsidian:"),
    ("[r]: file:///etc/passwd", "file:"),
    ("<img src=x onerror=alert(1)>", "<img"),
    ("~~~dataview\nLIST\n~~~", "~~~dataview"),
    ("> ```dataviewjs\n> dv\n> ```", "dataviewjs"),
    ("`$= dv.current()`", "`$="),
    ("```\n<!-- linkgraph:end -->\n```", "<!-- linkgraph:"),
    ("a\u202eb\x00c", "\u202e")])
def test_hostile_markdown_is_neutralised(hostile, forbidden):
    assert forbidden not in safe_markdown(hostile)


def test_unclosed_fence_is_closed():
    assert safe_markdown("```py\nx = 1").endswith("\n```")


def test_ordinary_markdown_is_unchanged():
    text = "# T\n\nSome *text* with [a link](https://e.com/a_(b)) and `a < b`.\n\n```py\nx<1\n```"
    assert safe_markdown(text) == text
