"""Reference behaviour for the two algorithms that must match exactly.

The build may restructure this, but tests must reproduce url_vectors.json and scoring_vectors.json.
"""
import re
from urllib.parse import quote, urlsplit, urlunsplit

TRACKING = {"gclid", "fbclid", "msclkid", "mc_cid", "mc_eid", "igshid"}  # plus every utm_*
_UNRESERVED = set(b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def _percent(text: str, safe: str) -> str:
    def fix(m):
        value = int(m[1], 16)
        return chr(value) if value in _UNRESERVED else "%" + m[1].upper()
    return quote(re.sub(r"%([0-9a-fA-F]{2})", fix, text), safe=safe + "%")


def _remove_dots(path: str) -> str:
    out, parts = [], path.split("/")
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        if part == ".":
            if last:
                out.append("")
        elif part == "..":
            if len(out) > 1:
                out.pop()
            if last:
                out.append("")
        else:
            out.append(part)
    return "/".join(out) or "/"


def normalize_url(url: str) -> str:
    """Return the identity key of a web URL. Raises ValueError(reason_code)."""
    s = urlsplit(url.strip())
    scheme = s.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("unsupported_scheme")
    if s.username is not None or s.password is not None:
        raise ValueError("credentials_in_url")
    host = (s.hostname or "").rstrip(".")
    if not host:
        raise ValueError("no_host")
    host = f"[{host}]" if ":" in host else host.encode("idna").decode()
    netloc = host if s.port in (None, {"http": 80, "https": 443}[scheme]) else f"{host}:{s.port}"
    path = _remove_dots(_percent(s.path or "/", "/:@!$&'()*+,;="))
    params = [p for p in s.query.split("&")
              if p and p.split("=")[0].lower() not in TRACKING and not p.lower().startswith("utm_")]
    # Stable sort by name: repeated names keep their order, because order can carry meaning there.
    query = "&".join(sorted((_percent(p, "=/?:@!$'()*+,;") for p in params), key=lambda p: p.split("=")[0]))
    fragment = s.fragment if s.fragment.startswith(("/", "!/")) else ""  # single-page-app routes
    return urlunsplit((scheme, netloc, path, query, fragment))


WEIGHTS = {"relevance": .40, "support": .20, "novelty": .15, "position": .15, "locality": .10}
POSITION = {"body": 1.0, "list": .8, "data": .6, "aside": .3, "nav": .2, "footer": .1}
LOCALITY = {"same_section": 1.0, "same_host": .7, "related_host": .5, "external": .3}


def score_link(*, relevance, distinct_sources, novelty, position, locality, boilerplate, generic_anchor):
    """Return (parts, penalty, score). relevance and novelty are already 0..1."""
    parts = {"relevance": relevance, "support": round(distinct_sources / (distinct_sources + 2), 4),
             "novelty": novelty, "position": POSITION[position], "locality": LOCALITY[locality]}
    penalty = (.30 if boilerplate else 0) + (.10 if generic_anchor else 0)
    return parts, penalty, round(max(0, min(1, sum(WEIGHTS[k] * parts[k] for k in WEIGHTS) - penalty)), 4)
