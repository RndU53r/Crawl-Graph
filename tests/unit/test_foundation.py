import pytest

from linkgraph import config, registry
from linkgraph.errors import LinkGraphError, status_for


def test_unknown_name_lists_known_names():
    with pytest.raises(LinkGraphError) as caught:
        registry.create("fetcher", "nope")
    assert "web" in caught.value.message and "folder" in caught.value.message


@pytest.mark.parametrize("body", ['{"nope": 1}', '{"limits": {"nope": 1}}',
                                  '{"limits": {"workers": 0}}', '{"weights": {"relevance": "x"}}', "["])
def test_bad_config_is_an_error(tmp_path, body):
    path = tmp_path / "config.json"
    path.write_text(body)
    with pytest.raises(LinkGraphError) as caught:
        config.load(path)
    assert caught.value.code == "config_error"


def test_config_overrides_one_limit(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"limits": {"max_files": 9}}')
    loaded = config.load(path)
    assert loaded.limits.max_files == 9 and loaded.limits.max_redirects == 5


def test_status_for_code():
    assert status_for("private_address") == "blocked"
    assert status_for("login_form") == "needs_login"
    assert status_for("too_large") == "skipped"
    assert status_for("timeout") == "failed"
