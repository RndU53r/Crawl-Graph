"""The built skill and plugin, as a user gets them."""
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "packaging"))
import build_dist

PLUGIN = ROOT / build_dist.PLUGIN


def files(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("dist")
    build_dist.build(out)
    return out


def test_committed_plugin_matches_the_sources(built):
    fresh, committed = files(built / build_dist.PLUGIN), files(PLUGIN)
    assert sorted(fresh) == sorted(committed)
    assert [name for name in fresh if fresh[name] != committed[name]] == [], \
        "run: uv run python packaging/build_dist.py"


def test_zips_hold_the_skill_and_the_plugin(built):
    with zipfile.ZipFile(built / "dist" / "crawl-and-graph.skill") as skill:
        assert "crawl-and-graph/SKILL.md" in skill.namelist()
        assert all(n.startswith("crawl-and-graph/") for n in skill.namelist())
    with zipfile.ZipFile(built / "dist" / "crawl-and-graph-plugin.zip") as plugin:
        names = plugin.namelist()
        assert ".claude-plugin/plugin.json" in names and "hooks/hooks.json" in names
        assert not any(n.startswith("bin/") or "__pycache__" in n for n in names)


def test_built_skill_crawls_with_nothing_installed_and_stays_unchanged(built, tmp_path):
    skill = tmp_path / "skill"
    shutil.copytree(built / build_dist.PLUGIN / "skills" / "crawl-and-graph", skill)
    before = files(skill)
    notes = tmp_path / "notes"      # made here: git does not keep an empty fixture folder
    notes.mkdir()
    (notes / "note.md").write_text("# A note\n\nSomething to read.\n")
    run = subprocess.run(
        [sys.executable, "-I", "-S", str(skill / "scripts" / "lg.py"), "crawl", str(notes),
         "--workspace", str(tmp_path / "ws")],
        capture_output=True, text=True, timeout=120, check=False)
    out = json.loads(run.stdout)
    assert run.returncode == 0 and out["ok"], run.stdout + run.stderr
    assert out["data"]["read"], out
    assert (tmp_path / "ws" / "graph.html").is_file()
    assert files(skill) == before and not list(skill.rglob("__pycache__"))


def test_old_python_is_reported(tmp_path):
    launcher = (ROOT / "packaging/skill/scripts/lg.py").read_text()
    script = tmp_path / "old.py"
    script.write_text(launcher.replace("MINIMUM = (3, 11, 5)", "MINIMUM = (99, 0, 0)"))
    run = subprocess.run([sys.executable, str(script)], capture_output=True, text=True,
                         check=False)
    assert run.returncode == 1 and json.loads(run.stdout)["error"] == "old_python"


@pytest.mark.parametrize("name,content", [
    ("x.so", ""), ("x.pyd", ""),
    ("a-1.dist-info/WHEEL", "Root-Is-Purelib: false\nTag: py3-none-any\n"),
    ("a-1.dist-info/WHEEL", "Root-Is-Purelib: true\nTag: cp311-cp311-macosx_11_0_arm64\n")])
def test_build_fails_on_a_compiled_library(tmp_path, name, content):
    (tmp_path / name).parent.mkdir(exist_ok=True)
    (tmp_path / name).write_text(content)
    with pytest.raises(build_dist.BuildError):
        build_dist.check_pure(tmp_path)


def test_build_fails_on_a_changed_graph_library(tmp_path):
    assets = tmp_path / "render" / "assets"
    assets.mkdir(parents=True)
    (assets / "vis-network.min.js").write_text("alert(1)")
    with pytest.raises(build_dist.BuildError, match="hash"):
        build_dist.check_graph_library(tmp_path)


@pytest.mark.parametrize("text", ["no front matter", "---\nname: a\nhooks: x\n---\n"])
def test_build_fails_on_non_standard_front_matter(text):
    with pytest.raises(build_dist.BuildError):
        build_dist.check_front_matter(text)


def test_build_fails_on_a_top_level_bin(tmp_path):
    (tmp_path / "bin").mkdir()
    with pytest.raises(build_dist.BuildError):
        build_dist.check_plugin(tmp_path)


def test_version_is_the_same_everywhere():
    plugin = json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text())
    skill = (PLUGIN / "skills/crawl-and-graph/SKILL.md").read_text()
    project = (ROOT / "pyproject.toml").read_text()
    version = plugin["version"]
    assert f'version: "{version}"' in skill and f'version = "{version}"' in project


@pytest.mark.skipif(not shutil.which("claude"), reason="Claude Code is not installed")
@pytest.mark.parametrize("target", [PLUGIN, ROOT])
def test_claude_accepts_the_plugin(target):
    run = subprocess.run(["claude", "plugin", "validate", "--strict", str(target)],
                         capture_output=True, text=True, timeout=120, check=False)
    assert run.returncode == 0, run.stdout + run.stderr
