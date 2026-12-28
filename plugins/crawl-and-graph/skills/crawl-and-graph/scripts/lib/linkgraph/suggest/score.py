"""Which unread links are worth reading: eligibility, score and stable order (LLD 10.2, 10.3).

Everything here reads the store only. It never touches the network.
"""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote, urlsplit

from protego import Protego

from .. import terms, urls
from ..config import WEIGHTS
from ..net.guard import is_public
from ..net.robots import TOKEN
from ..terms import tokenize

POSITION = {"body": 1.0, "list": .8, "data": .6, "aside": .3, "nav": .2, "footer": .1}
LOCALITY = {"same_section": 1.0, "same_host": .7, "related_host": .5, "external": .3}
BOILERPLATE_PENALTY, GENERIC_PENALTY = .30, .10
STRONGEST_TERMS = 12

_GENERIC_ANCHORS = frozenset({"", "here", "click here", "read more", "link", "more"})
_EXTENSIONS = """
    png jpg jpeg gif webp svg ico bmp tif tiff avif
    mp4 webm mov avi mkv mp3 wav ogg flac m4a
    zip gz tgz bz2 xz tar 7z rar dmg iso exe msi apk deb rpm
    css js mjs map woff woff2 ttf otf eot
"""
_UNSUPPORTED = frozenset(_EXTENSIONS.split())
_ACTIONS = frozenset({"logout", "signout", "delete", "remove", "unsubscribe", "addtocart", "share"})
_DATED = re.compile(r"/(19|20)\d\d[/-](0?[1-9]|1[0-2])(?=[/-]|$)")
_SEPARATORS = re.compile(r"[-_./]")
_TEMPLATE = re.compile(r"\{[^{}]*\}")      # "releases{/id}", as APIs print them


@dataclass(frozen=True)
class Candidate:
    """One eligible link, with the facts its reasons are written from."""

    node_id: str
    key: str
    url: str
    host: str                       # '' for a file
    depth: int
    score: float
    parts: dict
    penalty: float
    sources: int                    # read pages that link to it outside menus and footers
    locality: str
    matched: tuple[str, ...]        # goal (or strongest) terms found in the link
    robots_checked: bool


@dataclass(frozen=True)
class Ranking:
    candidates: tuple[Candidate, ...]
    excluded: dict[str, int]        # reason -> number of links left out


def score_link(*, relevance: float, distinct_sources: int, novelty: float, position: str,
               locality: str, boilerplate: bool, generic_anchor: bool,
               weights: dict = WEIGHTS) -> tuple[dict, float, float]:
    """Return (parts, penalty, score). ``relevance`` and ``novelty`` are already 0..1."""
    parts = {"relevance": relevance, "support": round(distinct_sources / (distinct_sources + 2), 4),
             "novelty": novelty, "position": POSITION[position], "locality": LOCALITY[locality]}
    penalty = (BOILERPLATE_PENALTY if boilerplate else 0) + (GENERIC_PENALTY if generic_anchor else 0)
    total = sum(weights[name] * parts[name] for name in parts) - penalty
    return parts, penalty, round(max(0.0, min(1.0, total)), 4)


def _is_web(url: str) -> bool:
    return url.startswith(("http://", "https://"))


def _words(text: str) -> set[str]:
    """Terms of ``text``, with hyphenated and dotted words also counted by their pieces."""
    return set(tokenize(text)) | set(tokenize(_SEPARATORS.sub(" ", text)))


def exclusion(url: str, dated_pages: Counter) -> str | None:
    """Why ``url`` must not be suggested, judged from the address alone. None if it may be."""
    split = urlsplit(url) if _is_web(url) else None
    path = unquote(split.path if split else url).lower()
    segments = [s for s in path.split("/") if s]
    name = segments[-1] if segments else ""
    if "." in name and name.rsplit(".", 1)[1] in _UNSUPPORTED:
        return "unsupported_type"
    if not split:
        return None
    params = parse_qsl(split.query, keep_blank_values=True)
    names = [s.rsplit(".", 1)[0] for s in segments] + [key for key, _ in params]
    if any(re.sub(r"[-_ +]", "", n.lower()) in _ACTIONS for n in names):
        return "action_link"
    if (_TEMPLATE.search(path) or len(segments) > 8 or len(params) > 4 or max(Counter(segments).values(), default=0) >= 3
            or (_DATED.search(path) and dated_pages[split.hostname] > 20)):
        return "trap_pattern"
    host = split.hostname or ""
    if host == "localhost" or host.endswith(".localhost"):
        return "private_address"
    try:
        if not is_public(host):
            return "private_address"
    except ValueError:
        pass                        # a name, not a literal address
    return None


def _robots(url: str, hosts: dict, parsed: dict) -> tuple[bool, bool]:
    """(checked, blocked), using only a robots file that is already cached."""
    origin = urls.origin_of(url)
    row = hosts.get(origin) or {}
    if row.get("robots_state") != "ok":
        return row.get("robots_state") == "none", False
    if origin not in parsed:
        parsed[origin] = Protego.parse(row["robots_body"] or "")
    return True, not parsed[origin].can_fetch(url, TOKEN)


def _locality(source, target) -> str:
    if not (_is_web(source.fetch_ref) and _is_web(target.fetch_ref)):
        return "same_host" if source.source_id == target.source_id else "external"
    a, b = urlsplit(source.fetch_ref), urlsplit(target.fetch_ref)
    if a.hostname == b.hostname:
        same = a.path.rsplit("/", 1)[0] == b.path.rsplit("/", 1)[0]
        return "same_section" if same else "same_host"
    return "related_host" if urls.same_site(a.hostname or "", b.hostname or "") else "external"


def rank(store, weights: dict = WEIGHTS) -> Ranking:
    """Score every eligible link: best first, then nearest, then by key, so ties never move."""
    read = {node.node_id: node for node in store.read_nodes()}
    incoming: dict[str, list[dict]] = defaultdict(list)
    for link in store.links(open_only=True):
        if link["kind"] == "links_to" and link["src_id"] in read:
            incoming[link["dst_id"]].append(link)

    nodes = store.nodes()
    pages_per_host = Counter(urls.host_of(n.fetch_ref) for n in read.values()
                             if _is_web(n.fetch_ref))
    dated_pages = Counter(urls.host_of(n.fetch_ref) for n in nodes
                          if _is_web(n.fetch_ref) and _DATED.search(urlsplit(n.fetch_ref).path))
    goal = store.goal()
    wanted = set(tokenize(goal)) if goal else set(store.strongest_terms(STRONGEST_TERMS))
    seen = store.term_totals()
    hosts, parsed = store.hosts(), {}

    found, excluded = [], Counter()
    for node in nodes:
        links = incoming.get(node.node_id)
        if not links or node.status != "discovered":
            continue
        url = node.fetch_ref
        web = _is_web(url)
        reason = exclusion(url, dated_pages)
        checked = True
        if reason is None and web:
            checked, blocked = _robots(url, hosts, parsed)
            reason = "robots_blocked" if blocked else None
        if reason:
            excluded[reason] += 1
            continue

        texts = [" ".join((link["anchor"], link["section"], link["context"])) for link in links]
        path = unquote(urlsplit(url).path if web else url)
        own = set(terms.tokenize(_SEPARATORS.sub(" ", path)))
        for text in texts:
            own |= _words(text)
        matched = tuple(sorted(wanted & own))
        relevance = min(1.0, len(matched) / min(3, len(wanted))) if wanted else 0.0
        novelty = sum(1 / (1 + seen.get(t, 0)) for t in sorted(own)) / len(own) if own else 0.0
        sources = len({link["src_id"] for link in links
                       if link["position"] not in ("nav", "footer")})
        locality = max((_locality(read[link["src_id"]], node) for link in links), key=LOCALITY.get)
        linking = Counter(urls.host_of(read[src].fetch_ref)
                          for src in {link["src_id"] for link in links}
                          if _is_web(read[src].fetch_ref))
        boilerplate = any(pages_per_host[h] >= 5 and n / pages_per_host[h] >= .6
                          for h, n in linking.items())
        anchors = [" ".join(link["anchor"].lower().split()) for link in links]
        parts, penalty, score = score_link(
            relevance=round(relevance, 4), distinct_sources=sources, novelty=round(novelty, 4),
            position=max((link["position"] for link in links), key=POSITION.get),
            locality=locality, boilerplate=boilerplate,
            generic_anchor=all(a in _GENERIC_ANCHORS for a in anchors), weights=weights)
        found.append(Candidate(
            node.node_id, node.node_key, url, urls.host_of(url) if web else "", node.depth,
            score, parts, penalty, sources, locality, matched, checked))
    found.sort(key=lambda c: (-c.score, c.depth, c.key))
    return Ranking(tuple(found), dict(sorted(excluded.items())))


def shortlist(candidates, limit: int = 20, per_host: int = 8) -> list[Candidate]:
    """Up to ``limit`` candidates in order, at most ``per_host`` from one host. When that
    cannot fill the list, the cap rises one place at a time so hosts share the rest."""
    wanted = min(limit, len(candidates))
    cap = per_host
    while True:
        used: Counter = Counter()
        chosen = []
        for candidate in candidates:
            if len(chosen) < wanted and used[candidate.host] < cap:
                used[candidate.host] += 1
                chosen.append(candidate)
        if len(chosen) == wanted:
            return chosen
        cap += 1
