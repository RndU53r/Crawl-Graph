import os

import pytest

from linkgraph.errors import LinkGraphError
from linkgraph.fetchers.folder import FolderFetcher, check_root, list_files, secret_name
from linkgraph.model import Limits, SourceRef

FAKE_KEY = "ghp_" + "A1b2" * 10


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "project"
    files = {
        "README.md": "# Project", "docs/a.md": "a", "docs/.gitignore": "private.md\n",
        "docs/private.md": "x", ".gitignore": "out/\n*.log\n", "out/x.md": "x", "x.log": "x",
        "notes.md": f"token {FAKE_KEY}", ".env": "K=1", ".env.example": "K=",
        "keys/id_rsa": "x", ".ssh/config": "x", "node_modules/p/readme.md": "x",
        "package-lock.json": "{}", "main.py": "print(1)",
    }
    for name, text in files.items():
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    (tmp_path / "outside.md").write_text("outside secret")
    os.symlink(tmp_path / "outside.md", base / "leak.md")
    os.symlink(tmp_path, base / "leakdir")
    os.mkfifo(base / "pipe.md")
    return base.resolve()


def read(root, rel):
    return FolderFetcher(root, "s_1").fetch(SourceRef("n", "folder", rel), Limits())


def test_walk_applies_every_rule(root):
    listing = list_files(root)
    assert listing.files == ["README.md", "docs/a.md", "notes.md"]
    reasons = dict(listing.skipped)
    assert reasons[".env"] == "secret_file" and reasons["keys/id_rsa"] == "secret_file"
    assert reasons["leak.md"] == "outside_root" and reasons["leakdir"] == "outside_root"
    assert listing.other[".py"] == 1


@pytest.mark.parametrize("rel,code", [
    ("leak.md", "outside_root"), ("leakdir/outside.md", "outside_root"),
    ("../outside.md", "outside_root"), (".env", "secret_file"),
    ("notes.md", "secret_content"), ("main.py", "unsupported_type"), ("gone.md", "not_found")])
def test_reading_is_confined(root, rel, code):
    with pytest.raises(LinkGraphError) as caught:
        read(root, rel)
    assert caught.value.code == code
    assert FAKE_KEY not in caught.value.message


def test_a_normal_file_is_read(root):
    fetched = read(root, "README.md")
    assert fetched.body == b"# Project" and fetched.final_ref == "file:s_1/README.md"


def test_secret_names():
    assert secret_name(".aws/credentials") and secret_name("a/server.PEM")
    assert not secret_name(".env.example") and not secret_name("monkey.md")


@pytest.mark.parametrize("path", ["/", "~"])
def test_disk_and_home_are_refused(path):
    from pathlib import Path
    with pytest.raises(LinkGraphError):
        check_root(Path(path))


def test_credential_folder_above_the_root_is_still_refused(tmp_path):
    cache = tmp_path / ".aws" / "sso" / "cache"
    cache.mkdir(parents=True)
    (cache / "token.json").write_text("{}")
    with pytest.raises(LinkGraphError) as caught:
        read(cache.resolve(), "token.json")
    assert caught.value.code == "secret_file"


def test_an_unreadable_entry_is_skipped_not_fatal(tmp_path, monkeypatch):
    (tmp_path / "bad.md").write_text("x")
    (tmp_path / "ok.md").write_text("x")
    real = os.scandir

    class Broken:
        def __init__(self, entry):
            self.name, self.path = entry.name, entry.path

        def is_symlink(self):
            raise OSError(9, "Bad file descriptor")

    class Ok:
        def __init__(self, entry):
            self.name, self.path = entry.name, entry.path
            self.is_symlink, self.is_dir, self.is_file = \
                entry.is_symlink, entry.is_dir, entry.is_file

    monkeypatch.setattr(os, "scandir",
                        lambda p: [(Broken if e.name == "bad.md" else Ok)(e) for e in real(p)])
    listing = list_files(tmp_path)
    assert listing.files == ["ok.md"] and listing.skipped == [("bad.md", "not_found")]
