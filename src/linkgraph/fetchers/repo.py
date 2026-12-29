"""Git repositories: cloned with isolated configuration, then read, never run."""
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import quote, urlsplit

from ..errors import LinkGraphError
from ..model import Fetched, Limits, SourceRef
from ..net.client import proxy_for
from ..net.guard import Guard

_HOSTS = ("github.com", "gitlab.com", "bitbucket.org")
_BRANCH = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_./-]{0,200}")
DOC_SUFFIXES = {".md", ".mdx", ".rst", ".txt"}
LANGUAGES = {".py": "Python", ".js": "JavaScript", ".ts": "TypeScript", ".go": "Go",
             ".rs": "Rust", ".java": "Java", ".rb": "Ruby", ".c": "C", ".cpp": "C++",
             ".cs": "C#", ".php": "PHP", ".swift": "Swift", ".kt": "Kotlin", ".sh": "Shell"}


def parse_repo_url(ref: str) -> tuple[str, str | None] | None:
    """(clone URL, branch) when ``ref`` names a repository, else None."""
    try:
        split = urlsplit(ref.strip())
    except ValueError:
        return None
    if split.scheme.lower() not in ("http", "https") or split.query or split.fragment \
            or "@" in split.netloc:
        return None
    parts = [p for p in split.path.split("/") if p]
    host = (split.hostname or "").lower()
    base = f"{split.scheme.lower()}://{split.netloc.lower()}"
    if host in _HOSTS and len(parts) >= 2:
        name = parts[1].removesuffix(".git")
        clone = f"{base}/{parts[0]}/{name}.git"       # the suffix avoids a redirect
        if len(parts) == 2:
            return clone, None
        if len(parts) >= 4 and parts[2] == "tree":
            return clone, "/".join(parts[3:])
        return None
    if parts and parts[-1].endswith(".git"):
        return f"{base}/{'/'.join(parts)}", None
    return None


def blob_url(clone_url: str, branch: str, relpath: str) -> str | None:
    """The web address of a file, so links from pages reach the same node."""
    base = clone_url.removesuffix(".git")
    host = urlsplit(clone_url).hostname
    middle = {"github.com": "blob", "gitlab.com": "-/blob", "bitbucket.org": "src"}.get(host)
    if not middle:
        return None
    # File and branch names come from the repository: a literal "%2e%2e" must not become "..".
    branch, relpath = (quote(part, safe="/!$&'()*+,;=:@", errors="surrogateescape")
                       for part in (branch, relpath))
    return f"{base}/{middle}/{branch}/{relpath}"


def _environment(home: str, clone_url: str) -> dict:
    """Nothing from the user's git setup: no config, no credentials, no prompts."""
    split = urlsplit(clone_url)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home, "XDG_CONFIG_HOME": home,
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
           "GIT_LFS_SKIP_SMUDGE": "1", "GIT_ASKPASS": "true", "LC_ALL": "C"}
    proxy = proxy_for(split.scheme, split.hostname or "")
    if proxy:
        env[f"{split.scheme}_proxy"] = proxy
    return env


def _require_modern_git() -> None:
    """http.curloptResolve, which pins the address, arrived in git 2.37."""
    try:
        text = subprocess.run(["git", "--version"], capture_output=True, timeout=10,
                              check=True).stdout.decode()
    except (OSError, subprocess.SubprocessError) as exc:
        raise LinkGraphError("git_error", "git is not available") from exc
    found = re.search(r"(\d+)\.(\d+)", text)
    if not found or (int(found[1]), int(found[2])) < (2, 37):
        raise LinkGraphError("git_error", "git 2.37 or later is needed")


def _validated(clone_url: str, guard: Guard) -> tuple[str, str, int, str]:
    """(scheme, host, port, URL rebuilt from exactly what was checked)."""
    scheme, host, port = guard.check_url(clone_url)
    netloc = f"[{host}]" if ":" in host else host
    return scheme, host, port, f"{scheme}://{netloc}:{port}{urlsplit(clone_url).path}"


def _options(scheme: str, host: str, port: int, guard: Guard) -> list[str]:
    settings = ["core.hooksPath=" + os.devnull, "core.symlinks=false", "credential.helper=",
                "protocol.allow=never", f"protocol.{scheme}.allow=always",
                "http.followRedirects=false", "submodule.recurse=false"]
    if proxy_for(scheme, host) is not None:
        guard.check_behind_proxy(host, port)
    else:
        address = guard.checked_addresses(host, port)[0]
        if ":" in address:
            address = f"[{address}]"
        if host != address.strip("[]"):
            settings.append(f"http.curloptResolve={host}:{port}:{address}")
    return [x for s in settings for x in ("-c", s)]


def _size(folder: Path) -> int:
    total = 0
    for base, _dirs, files in os.walk(folder):
        for name in files:
            try:
                total += os.lstat(os.path.join(base, name)).st_size
            except OSError:
                pass
    return total


class RepoFetcher:
    name = "repo"

    def __init__(self, cache: Path, guard: Guard):
        self.cache = cache
        self.guard = guard

    def handles(self, ref: str) -> bool:
        return parse_repo_url(ref) is not None

    def fetch(self, source: SourceRef, limits: Limits) -> Fetched:
        raise LinkGraphError("git_error", "A repository is read by cloning it")

    def clone(self, clone_url: str, branch: str | None, name: str, limits: Limits) \
            -> tuple[Path, str, str, set[str]]:
        """Shallow clone into the cache. Returns (folder, commit, branch, tracked paths)."""
        if branch is not None and (not _BRANCH.fullmatch(branch) or ".." in branch):
            raise LinkGraphError("git_error", "That branch name is not accepted")
        _require_modern_git()
        scheme, host, port, url = _validated(clone_url, self.guard)
        options = _options(scheme, host, port, self.guard)
        self.cache.mkdir(parents=True, exist_ok=True, mode=0o700)
        target = self.cache / name
        if target.is_symlink() or target.exists():
            shutil.rmtree(target)                     # the cache holds nothing of value
        with tempfile.TemporaryDirectory(dir=self.cache) as home:
            env = _environment(home, url)
            command = ["git", *options, "clone", "--quiet", "--depth", "1",
                       "--single-branch", "--no-tags", "--no-recurse-submodules"]
            if branch:
                command += ["--branch", branch]
            command += ["--", url, str(target)]
            try:
                self._run_bounded(command, env, target, limits)
                commit = self._git(env, target, "rev-parse", "HEAD").strip()
                current = self._git(env, target, "rev-parse", "--abbrev-ref", "HEAD").strip()
                tracked = set(self._git(env, target, "ls-files", "-z").split("\0")) - {""}
            except LinkGraphError:
                shutil.rmtree(target, ignore_errors=True)
                raise
        return target.resolve(), commit, current, tracked

    def _run_bounded(self, command, env, target, limits) -> None:
        try:
            process = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       start_new_session=True)
        except OSError as exc:
            raise LinkGraphError("git_error", "git is not available") from exc
        deadline = time.monotonic() + limits.git_timeout
        try:
            while True:
                try:
                    code = process.wait(timeout=0.5)
                    break
                except subprocess.TimeoutExpired:
                    if time.monotonic() > deadline:
                        raise LinkGraphError("timeout", "Cloning took too long", True) from None
                    if _size(target) > limits.max_repo_bytes:
                        raise LinkGraphError("too_large", "The repository is too large") from None
        finally:
            if process.poll() is None:
                os.killpg(process.pid, 9)
                process.wait()
        if code != 0:
            raise LinkGraphError("git_error", "The repository could not be cloned")
        if _size(target) > limits.max_repo_bytes:
            raise LinkGraphError("too_large", "The repository is too large")

    def _git(self, env, folder, *args) -> str:
        try:
            done = subprocess.run(["git", "-c", "core.hooksPath=" + os.devnull,
                                   "-c", "core.fsmonitor=false", "-C", str(folder), *args],
                                  env=env, capture_output=True, timeout=60, check=True)
        except (OSError, subprocess.SubprocessError) as exc:
            raise LinkGraphError("git_error", "git failed") from exc
        return done.stdout.decode("utf-8", "surrogateescape")
