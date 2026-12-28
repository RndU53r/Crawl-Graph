"""Shared types and the interfaces that extensions implement."""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

MB = 1024 * 1024

# One sentence for each reason code a verdict can carry.
REASON_TEXT = {
    "no_links_left": "There is no unread link left to follow.",
    "only_weak_links": "Only weak links are left.",
    "goal_covered": "The pages read already cover the goal.",
    "little_new": "Recent pages added little that was new.",
    "goal_gaps": "Parts of the goal are not covered yet.",
    "new_material": "The unread links look likely to add something new.",
    "judged_enough": "Claude judged that the pages read are enough for the goal.",
}


@dataclass(frozen=True)
class Limits:
    """Resource bounds. ``config.json`` may override any of them."""

    connect_timeout: float = 10
    read_timeout: float = 30
    total_timeout: float = 60
    max_redirects: int = 5
    max_text_bytes: int = 10 * MB
    max_robots_bytes: int = 500 * 1024
    max_pdf_bytes: int = 50 * MB
    max_pdf_pages: int = 2000
    max_json_links: int = 5000
    max_links_per_page: int = 5000
    workers: int = 4
    host_delay: float = 1.0
    max_crawl_delay: float = 30
    tries: int = 3
    max_retry_after: float = 120
    extract_timeout: float = 60
    extract_memory_bytes: int = 1024 * MB
    max_files: int = 500
    git_timeout: float = 180
    max_repo_bytes: int = 500 * MB
    fetch_limit: int = 25


@dataclass(frozen=True)
class SourceRef:
    """What to read."""

    node_id: str
    kind: str                       # 'web' | 'folder' | 'repo'
    ref: str                        # URL or absolute path
    etag: str | None = None
    last_modified: str | None = None


@dataclass(frozen=True)
class Fetched:
    """Raw result of a fetch."""

    ref: str
    final_ref: str
    redirects: tuple[str, ...] = ()
    status: int | None = None
    mime: str = "text/plain"        # sniffed, lower case, no parameters
    charset: str | None = None
    body: bytes = b""
    etag: str | None = None
    last_modified: str | None = None
    truncated: bool = False
    not_modified: bool = False
    via: str = "http"
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class FoundLink:
    """A link found in a document, not yet normalized."""

    url: str
    anchor: str = ""
    section: str = ""
    context: str = ""
    locator: str = ""
    position: str = "body"          # body | list | nav | aside | footer | data
    nofollow: bool = False


@dataclass(frozen=True)
class Document:
    """Result of extraction."""

    title: str = ""
    description: str = ""
    markdown: str = ""
    body_without_links: str = ""    # for term counts
    headings: tuple[str, ...] = ()
    links: tuple[FoundLink, ...] = ()
    links_complete: bool = True
    canonical: str | None = None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class Node:
    """One stored page, file or repository."""

    node_id: str
    node_key: str
    source_id: str
    kind: str
    fetch_ref: str
    title: str | None
    description: str | None
    status: str
    status_reason: str | None
    origin: str
    access: str
    depth: int
    note_path: str | None
    current_snapshot_id: int | None
    attempts: int
    lease_until: str | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class RenderOptions:
    """Choices shared by all renderers."""

    include_private: bool = False
    now: str = ""


@dataclass
class RenderResult:
    """Files a renderer wrote, and files it refused to touch."""

    written: list[Path] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)


class Fetcher(Protocol):
    name: str

    def handles(self, ref: str) -> bool: ...
    def fetch(self, source: SourceRef, limits: Limits) -> Fetched: ...


class Extractor(Protocol):
    name: str

    def handles(self, mime: str, ref: str) -> bool: ...
    def extract(self, fetched: Fetched, limits: Limits) -> Document: ...


class Policy(Protocol):
    def may_fetch(self, node: Node) -> bool: ...


class Renderer(Protocol):
    name: str

    def render(self, store, out: Path, options: RenderOptions) -> RenderResult: ...
