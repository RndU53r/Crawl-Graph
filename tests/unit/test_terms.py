import pytest

from linkgraph import terms


@pytest.mark.parametrize("text,expected", [
    ("AI, Go and C#", ["ai", "go", "c#"]),
    ("The limits of a class", ["limit", "class"]),
    ("Node.js. F# x", ["node.j", "f#"]),      # the plural rule applies to every word
    ("ＡＰＩ keys", ["api", "key"]),
    ("", []),
])
def test_tokenize(text, expected):
    assert terms.tokenize(text) == expected


def test_counts():
    assert terms.term_counts("rate rates rating") == {"rate": 2, "rating": 1}
