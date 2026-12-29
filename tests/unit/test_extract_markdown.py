import re
import time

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


ACTIVE = {
    "image": re.compile(r"!\["),
    "wikilink": re.compile(r"\[\["),
    "html": re.compile(r"<[A-Za-z!/?%]"),
    "comment": re.compile(r"%%"),
    "plugin fence": re.compile(r"(`{3,}|~{3,})(?![`~\u2060])[^\n]*(dataview|tasks|button)", re.IGNORECASE),
    "inline query": re.compile(r"`\s*\$?="),
    "app link": re.compile(r"\b(javascript|obsidian|file|data|vbscript):\S", re.IGNORECASE),
}

HOSTILE = [
    "![x](https://track.example/p.gif)", "[![x](https://track.example/p.gif)](https://e.com)",
    "!![[secret]]", "!!![a](https://t.example/p)", "![[secret]]", "![a][ref]\n\n[ref]: https://t.example",
    "[x](javascript:alert(1))", "[x](obsidian://open?vault=a)", "[x](java&#115;cript:alert(1))",
    "[x](javascript\\:alert(1))", "[x](\njavascript:alert(1))", "> [r]: file:///etc/passwd",
    "- [r]: <JavaScript:x>", "<img src=x onerror=alert(1)>", "<http://e.com>",
    "~~~dataview\nLIST\n~~~", "> ```dataviewjs\n> dv\n> ```", "- ```dataviewjs\n  dv\n  ```",
    "1. > ~~~ {dataviewjs}\n", "```py\n```\n    ```\n```dataviewjs\nx\n```", "```\u00a0dataview\n",
    "`$= dv.current()`", "``\n= this``", "\\`<img src=x>`", "`a\n<img src=x>\n`", "see obsidian://x",
    "```js dataviewjs\n", "``` x ```dataview\n", "``` {.dataview}\n", "[x](\n> javascript:alert(1))",
    "> [x](\n> javascript:alert(1))", "> [r]:\n> javascript:x", "%%%a%%%", "%%%%",
    "```\n<!-- linkgraph:end -->\n```", "<% tp.system.prompt() %>", "%%hidden%%", "[[[[x]]]]"]


@pytest.mark.parametrize("hostile", HOSTILE)
def test_hostile_markdown_is_neutralised_in_any_context(hostile):
    for prefix in ("", "text ", "> ", "- ", "    ", "```\n", "`", "\\"):
        out = safe_markdown(prefix + hostile)
        found = [name for name, pattern in ACTIVE.items() if pattern.search(out)]
        assert not found, (prefix, found, out)
        assert safe_markdown(out) == out


def test_controls_and_markers_are_removed():
    out = safe_markdown("a\u202eb\x00c <!-- linkgraph:end -->")
    assert out.startswith("abc") and "<!-- linkgraph:" not in out


def test_unclosed_fence_is_closed():
    assert safe_markdown("```py\nx = 1").endswith("\n```")


def test_ordinary_markdown_is_unchanged():
    text = "# T\n\nSome *text* with [a link](https://e.com/a_(b)) and `a < b`.\n\n```py\nx<1\n```"
    assert safe_markdown(text) == text


@pytest.mark.parametrize("hostile", ["![" + "\\" * 60_000, "](" * 60_000, "![](" * 40_000,
                                     "`" + " " * 60_000, "[" * 60_000, "```" * 20_000])
def test_hostile_text_is_handled_quickly(hostile):
    started = time.monotonic()
    safe_markdown(hostile)
    assert time.monotonic() - started < 2


@pytest.mark.parametrize("padding", [" " * 500, "&#32;" * 120, "&Tab;" * 120])
def test_long_padding_cannot_hide_a_scheme(padding):
    assert "](" not in safe_markdown(f"[x]({padding}javascript:alert(1))")
