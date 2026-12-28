import sqlite3
import stat
import zipfile

import pytest

from linkgraph import bundle
from linkgraph.errors import LinkGraphError
from linkgraph.model import Limits
from linkgraph.store import Store


def refuse(tmp_path, build):
    path = tmp_path / "bad.zip"
    with zipfile.ZipFile(path, "w") as archive:
        build(archive)
    store = Store.open(tmp_path / "ws")
    with pytest.raises(LinkGraphError) as caught:
        bundle.import_zip(store, path, Limits())
    assert caught.value.code == "unsafe_zip"
    assert store.nodes() == []


@pytest.mark.parametrize("name", ["../evil", "/abs", "a/../../evil", "C:/x", "a\\..\\x"])
def test_escaping_paths(tmp_path, name):
    refuse(tmp_path, lambda z: z.writestr(name, "x"))
    assert not (tmp_path / "evil").exists()


def test_links_counts_and_sizes(tmp_path, monkeypatch):
    def link(archive):
        info = zipfile.ZipInfo("l")
        info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, "/etc/passwd")

    refuse(tmp_path, link)
    monkeypatch.setattr(bundle, "MAX_ENTRIES", 2)
    refuse(tmp_path, lambda z: [z.writestr(str(i), "") for i in range(3)])
    monkeypatch.setattr(bundle, "MAX_UNPACKED", 10)
    refuse(tmp_path, lambda z: z.writestr(".linkgraph/graph.db", "x" * 100))


def test_missing_or_planted_database(tmp_path):
    refuse(tmp_path, lambda z: z.writestr("readme", "x"))
    refuse(tmp_path, lambda z: z.writestr(".linkgraph/graph.db", b"not a database"))
    Store.open(tmp_path / "planted").close()
    db = tmp_path / "planted/.linkgraph/graph.db"
    connection = sqlite3.connect(db)
    connection.execute("CREATE TRIGGER t AFTER INSERT ON nodes BEGIN SELECT 1; END")
    connection.commit()
    connection.close()
    path = tmp_path / "bad.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.write(db, ".linkgraph/graph.db")
    with pytest.raises(LinkGraphError) as caught:
        bundle.import_zip(Store.open(tmp_path / "ws"), path, Limits())
    assert caught.value.code == "unsafe_workspace"


@pytest.mark.parametrize("claimed", ["9999-12-31T23:59:59Z", "2999-01-01T00:00:00Z",
                                     "9999-99-99T99:99:99Z", "zzzz", None])
def test_impossible_times_count_as_oldest(claimed):
    assert bundle._stamp(claimed) == "1970-01-01T00:00:00Z"
