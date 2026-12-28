"""Tokenizing and term counts."""
import re
import unicodedata
from collections import Counter

_TOKEN = re.compile(r"[^\W_][\w+#.-]*")
STOP_WORDS = frozenset(["a", "about", "above", "after", "again", "against", "all", "also", "am", "an", "and", "any", "are", "as", "at", "be", "because", "been", "before", "being", "below", "between", "both", "but", "by", "can", "could", "did", "do", "does", "doing", "down", "during", "each", "few", "for", "from", "further", "had", "has", "have", "having", "he", "her", "here", "hers", "him", "his", "how", "i", "if", "in", "into", "is", "it", "its", "just", "me", "more", "most", "my", "no", "nor", "not", "now", "of", "off", "on", "once", "only", "or", "other", "our", "ours", "out", "over", "own", "same", "she", "should", "so", "some", "such", "than", "that", "the", "their", "theirs", "them", "then", "there", "these", "they", "this", "those", "through", "to", "too", "under", "until", "up", "very", "was", "we", "were", "what", "when", "where", "which", "while", "who", "whom", "why", "will", "with", "would", "you", "your", "yours"])


def tokenize(text: str) -> list[str]:
    """Lower-cased terms without stop words. Short names such as AI, Go and C# survive."""
    out = []
    for token in _TOKEN.findall(unicodedata.normalize("NFKC", text).lower()):
        token = token.rstrip(".-")
        if len(token) <= 1 or token in STOP_WORDS:
            continue
        if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
            token = token[:-1]
        out.append(token)
    return out


def term_counts(text: str) -> Counter:
    return Counter(tokenize(text))
