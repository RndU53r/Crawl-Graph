"""Names to implementations. Modules are imported only when first used.

Registration happens in shipped code only: no file or workspace can name a module to load.
"""
from importlib import import_module

from .errors import LinkGraphError

_entries: dict[str, dict[str, str]] = {}


def register(kind: str, name: str, target: str) -> None:
    """Register ``"module:Class"`` under a kind and name."""
    _entries.setdefault(kind, {})[name] = target


def names(kind: str) -> list[str]:
    """Return registered names in registration order."""
    return list(_entries.get(kind, {}))


def create(kind: str, name: str, *args, **kwargs):
    """Import and construct the implementation registered as ``name``."""
    target = _entries.get(kind, {}).get(name)
    if target is None:
        known = ", ".join(sorted(names(kind))) or "none"
        raise LinkGraphError("unknown_name", f"Unknown {kind} '{name}'. Known: {known}")
    module, _, attribute = target.partition(":")
    return getattr(import_module(module), attribute)(*args, **kwargs)


for _kind, _name, _target in (
    ("fetcher", "web", "linkgraph.fetchers.web:WebFetcher"),
    ("fetcher", "folder", "linkgraph.fetchers.folder:FolderFetcher"),
    ("fetcher", "repo", "linkgraph.fetchers.repo:RepoFetcher"),
    ("fetcher", "ingest", "linkgraph.fetchers.ingest:IngestFetcher"),
    # Most specific first: the first extractor that handles a type wins.
    ("extractor", "html", "linkgraph.extractors.html:HtmlExtractor"),
    ("extractor", "markdown", "linkgraph.extractors.markdown:MarkdownExtractor"),
    ("extractor", "json", "linkgraph.extractors.json_:JsonExtractor"),
    ("extractor", "pdf", "linkgraph.extractors.pdf:PdfExtractor"),
    ("extractor", "text", "linkgraph.extractors.text:TextExtractor"),
    ("renderer", "vault", "linkgraph.render.vault:VaultRenderer"),
    ("renderer", "graph_json", "linkgraph.render.graph_json:GraphJsonRenderer"),
    ("renderer", "html", "linkgraph.render.html:HtmlRenderer"),
    ("policy", "suggest_only", "linkgraph.suggest.policy:SuggestOnlyPolicy"),
):
    register(_kind, _name, _target)
