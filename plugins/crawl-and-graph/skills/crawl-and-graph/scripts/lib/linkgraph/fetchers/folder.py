"""Files under one folder the user named. Nothing outside it is read."""
import os
import re
import stat
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from pathspec import GitIgnoreSpec

from ..errors import LinkGraphError
from ..model import Fetched, Limits, SourceRef

MIME = {".md": "text/markdown", ".mdx": "text/markdown", ".txt": "text/plain",
        ".rst": "text/plain", ".html": "text/html", ".htm": "text/html",
        ".json": "application/json", ".pdf": "application/pdf"}
_SKIP_DIRS = {".git", ".obsidian", ".linkgraph", "node_modules", ".venv", "venv", "env",
              "__pycache__", "build", "dist", "target", ".tox", ".mypy_cache", ".pytest_cache",
              "site-packages", ".next"}
_SECRET_DIRS = {".ssh", ".aws", ".gnupg", ".gcloud"}
_SECRET_NAMES = re.compile(
    r"(\.env(\..*)?|.*\.(pem|key|p12|pfx)|id_rsa.*|\.netrc|\.npmrc|\.pypirc|\.git-credentials)",
    re.IGNORECASE)
_LOCKFILES = re.compile(r"(.*\.lock|package-lock\.json|pnpm-lock\.yaml|npm-shrinkwrap\.json)",
                        re.IGNORECASE)
_SECRET_CONTENT = re.compile(
    rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY( BLOCK)?-----|AKIA[0-9A-Z]{16}|"
    rb"gh[pousr]_[A-Za-z0-9]{36,}|xox[abprs]-[A-Za-z0-9-]{10,}|\bsk-[A-Za-z0-9_-]{20,}")


def has_secret(data: bytes) -> bool:
    return bool(_SECRET_CONTENT.search(data))


def secret_name(relpath: str) -> bool:
    parts = relpath.split("/")
    if any(p.lower() in _SECRET_DIRS for p in parts[:-1]):
        return True
    return parts[-1].lower() != ".env.example" and bool(_SECRET_NAMES.fullmatch(parts[-1]))


def check_root(path: Path) -> Path:
    """Resolve a folder the user named, refusing ones too broad to mean it."""
    try:
        root = path.expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise LinkGraphError("not_found", "That folder does not exist") from exc
    if not root.is_dir():
        raise LinkGraphError("not_found", "That is not a folder")
    if root == Path(root.anchor) or root == Path.home().resolve():
        raise LinkGraphError("outside_root", "Name a folder, not the whole disk or home folder")
    if any(part.lower() in _SECRET_DIRS for part in root.parts):
        raise LinkGraphError("secret_file", "Folders that hold credentials are not read")
    return root


@dataclass
class Listing:
    files: list[str] = field(default_factory=list)              # relative, forward slashes
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (relative path, reason)
    other: Counter = field(default_factory=Counter)             # extension -> count


def _ignored(specs: list[tuple[str, GitIgnoreSpec]], relpath: str, is_dir: bool) -> bool:
    verdict = False
    for base, spec in specs:                     # deeper files come later and win
        local = relpath[len(base):] + ("/" if is_dir else "")
        result = spec.check_file(local).include
        if result is not None:
            verdict = result
    return verdict


def _spec_in(folder: str) -> GitIgnoreSpec | None:
    lines = []
    for name in (".gitignore", ".linkgraphignore"):
        data = _read_bounded(os.path.join(folder, name), 100_000)
        if data is not None:
            lines.extend(data.decode("utf-8", "replace").splitlines())
    return GitIgnoreSpec.from_lines(lines) if lines else None


def _read_bounded(path: str, limit: int) -> bytes | None:
    """Read a regular file without following a link. None if it is anything else."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | os.O_NONBLOCK)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            return None
        return handle.read(limit)


def list_files(root: Path, exclude: Path | None = None, only: set[str] | None = None) -> Listing:
    """Walk ``root`` in a stable order. ``only`` restricts to paths git tracks."""
    listing = Listing()
    stack: list[tuple[str, list]] = [("", [])]
    while stack:
        prefix, specs = stack.pop()
        folder = os.path.join(str(root), prefix)
        spec = _spec_in(folder)
        if spec:
            specs = specs + [(prefix, spec)]
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError:
            listing.skipped.append((prefix or ".", "not_found"))
            continue
        subfolders = []
        for entry in entries:
            rel = prefix + entry.name
            try:
                link = entry.is_symlink()
                is_dir = not link and entry.is_dir(follow_symlinks=False)
                is_file = not link and entry.is_file(follow_symlinks=False)
            except OSError:                               # one bad entry must not lose the rest
                listing.skipped.append((rel, "not_found"))
                continue
            if link:
                listing.skipped.append((rel, "outside_root"))
            elif is_dir:
                if entry.name.lower() in _SECRET_DIRS:
                    listing.skipped.append((rel, "secret_file"))
                elif entry.name not in _SKIP_DIRS and not _ignored(specs, rel, True) \
                        and not (exclude and Path(entry.path) == exclude):
                    subfolders.append((rel + "/", specs))
            elif not is_file:
                continue                              # pipes, sockets, devices
            elif only is not None and rel not in only:
                continue
            elif secret_name(rel):
                listing.skipped.append((rel, "secret_file"))
            elif _ignored(specs, rel, False) or _LOCKFILES.fullmatch(entry.name) \
                    or entry.name in (".gitignore", ".linkgraphignore"):
                continue
            elif Path(entry.name).suffix.lower() in MIME:
                listing.files.append(rel)
            else:
                listing.other[Path(entry.name).suffix.lower() or "(none)"] += 1
        stack.extend(reversed(subfolders))
    listing.files.sort()
    return listing


class FolderFetcher:
    name = "folder"

    def __init__(self, root: Path, source_id: str):
        self.root = root
        self.source_id = source_id

    def handles(self, ref: str) -> bool:
        return not ref.lower().startswith(("http://", "https://"))

    def fetch(self, source: SourceRef, limits: Limits) -> Fetched:
        """``source.ref`` is a path relative to the root."""
        relpath = source.ref
        path = self.root / relpath
        try:
            resolved = path.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise LinkGraphError("not_found", "The file is gone") from exc
        # resolve() differs if any part of the path is, or has become, a link.
        if resolved != path or not resolved.is_relative_to(self.root):
            raise LinkGraphError("outside_root", "The file leads outside the folder")
        if secret_name(relpath) or secret_name(resolved.as_posix()):
            raise LinkGraphError("secret_file", "Files that usually hold secrets are not read")
        mime = MIME.get(path.suffix.lower())
        if mime is None:
            raise LinkGraphError("unsupported_type", "This kind of file is not read")
        limit = limits.max_pdf_bytes if mime == "application/pdf" else limits.max_text_bytes
        data = _read_bounded(str(path), limit + 1)
        if data is None:
            raise LinkGraphError("not_found", "The file cannot be read")
        if len(data) > limit:
            raise LinkGraphError("too_large", "The file is larger than the limit")
        if has_secret(data):
            raise LinkGraphError("secret_content", "The file looks like it holds a secret")
        ref = f"file:{self.source_id}/{relpath}"
        return Fetched(ref=ref, final_ref=ref, mime=mime, body=data, via="file")
