import subprocess

import pytest

from linkgraph.errors import LinkGraphError
from linkgraph.fetchers.repo import RepoFetcher, blob_url, parse_repo_url
from linkgraph.model import Limits


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


@pytest.fixture
def served(tmp_path, site):
    work = tmp_path / "work"
    work.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    (work / "README.md").write_text("# Demo\nSee [guide](docs/guide.md).")
    (work / "docs").mkdir()
    (work / "docs" / "guide.md").write_text("guide")
    (work / "app.py").write_text("raise SystemExit('never run')")
    git(work, "add", "-A")
    git(work, "commit", "-qm", "one")
    root = tmp_path / "srv"
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(root / "demo.git")], check=True)
    hook = root / "demo.git" / "hooks" / "post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch {tmp_path}/hook-ran\n")
    hook.chmod(0o755)
    site.git_root = root
    return site.url + "/git/demo.git"


def test_clone_reads_and_runs_nothing(tmp_path, served, guard, monkeypatch):
    # A hostile global configuration must have no effect.
    config = tmp_path / "gitconfig"
    config.write_text(f"[core]\nhooksPath = {tmp_path}\n[url \"file:///nowhere\"]\n"
                      "insteadOf = http://\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    folder, commit, branch, tracked = RepoFetcher(tmp_path / "cache", guard).clone(
        served, None, "demo", Limits())
    assert branch == "main" and len(commit) == 40
    assert tracked == {"README.md", "docs/guide.md", "app.py"}
    assert (folder / "README.md").is_file() and not (tmp_path / "hook-ran").exists()


def test_private_address_is_refused(tmp_path):
    from linkgraph.net.guard import Guard
    with pytest.raises(LinkGraphError) as caught:
        RepoFetcher(tmp_path, Guard()).clone("http://127.0.0.1:8000/x.git", None, "x", Limits())
    assert caught.value.code == "private_address"


@pytest.mark.parametrize("branch", ["-x", "--upload-pack=touch", "a..b", "a b"])
def test_branch_names_cannot_be_options(tmp_path, guard, branch):
    with pytest.raises(LinkGraphError):
        RepoFetcher(tmp_path, guard).clone("https://e.com/x.git", branch, "x", Limits())


def test_failed_clone_leaves_nothing(tmp_path, site, guard):
    cache = tmp_path / "cache"
    with pytest.raises(LinkGraphError) as caught:
        RepoFetcher(cache, guard).clone(site.url + "/none.git", None, "none", Limits())
    assert caught.value.code == "git_error" and list(cache.iterdir()) == []


@pytest.mark.parametrize("ref,expected", [
    ("https://github.com/o/r", ("https://github.com/o/r.git", None)),
    ("https://github.com/o/r/tree/dev/x", ("https://github.com/o/r.git", "dev/x")),
    ("https://gitlab.com/o/r.git", ("https://gitlab.com/o/r.git", None)),
    ("https://e.com/x/y.git", ("https://e.com/x/y.git", None)),
    ("https://github.com/o/r/issues", None), ("https://e.com/page", None),
    ("git@github.com:o/r.git", None), ("ssh://e.com/r.git", None)])
def test_recognising_repositories(ref, expected):
    assert parse_repo_url(ref) == expected


def test_blob_address():
    assert blob_url("https://github.com/o/r.git", "main", "a.md") \
        == "https://github.com/o/r/blob/main/a.md"


@pytest.mark.parametrize("url", ["http://127.0.0.1:8000/x.git", "http://db.internal/x.git"])
def test_private_address_is_refused_behind_a_proxy(tmp_path, monkeypatch, url):
    from linkgraph.net.guard import Guard
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    with pytest.raises(LinkGraphError) as caught:
        RepoFetcher(tmp_path, Guard()).clone(url, None, "x", Limits())
    assert caught.value.code == "private_address"


def test_percent_in_a_host_is_refused(tmp_path, guard):
    with pytest.raises(LinkGraphError) as caught:
        RepoFetcher(tmp_path, guard).clone("https://e%2ecom/x.git", None, "x", Limits())
    assert caught.value.code == "private_address"


def test_file_names_cannot_climb_out_of_their_repository():
    from linkgraph.fetchers.repo import blob_url
    from linkgraph.urls import normalize_url
    address = blob_url("https://github.com/o/r.git", "main", "%2e%2e/%2E%2E/%2e%2e/other/x.md")
    assert normalize_url(address).startswith("https://github.com/o/r/blob/main/")
    assert blob_url("https://github.com/o/r.git", "main", "a (1)#?.md").endswith("/a%20(1)%23%3F.md")
