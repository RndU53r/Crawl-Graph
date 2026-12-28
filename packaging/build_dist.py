"""Build the plugin folder, the plugin ZIP and the .skill file from the sources.

    uv run python packaging/build_dist.py

The runtime libraries are installed from uv's cache at the versions and hashes in uv.lock.
Add --online if the cache does not hold them yet.
"""
import argparse
import email
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "crawl-and-graph"
PLUGIN = Path("plugins") / NAME
FRONT_MATTER_FIELDS = {"name", "description", "license", "compatibility", "metadata",
                       "allowed-tools"}
_COMPILED = {".so", ".pyd", ".dylib", ".dll"}
_INSTALL_RECORDS = ("RECORD", "INSTALLER", "REQUESTED", "direct_url.json", "uv_cache.json")


class BuildError(Exception):
    pass


def check_front_matter(skill_text: str) -> None:
    block = re.match(r"---\n(.*?)\n---\n", skill_text, re.DOTALL)
    if not block:
        raise BuildError("SKILL.md has no front matter")
    fields = {line.split(":", 1)[0] for line in block[1].splitlines()
              if line and not line[0].isspace()}
    if fields - FRONT_MATTER_FIELDS:
        raise BuildError(f"SKILL.md uses non-standard fields: {sorted(fields - FRONT_MATTER_FIELDS)}")


def check_pure(lib: Path) -> None:
    """Every library must be pure Python, or it would not run on another computer."""
    compiled = [p.name for p in lib.rglob("*") if p.suffix.lower() in _COMPILED]
    if compiled:
        raise BuildError(f"Compiled files: {compiled[:5]}")
    for record in lib.glob("*.dist-info/WHEEL"):
        wheel = email.message_from_string(record.read_text())
        if wheel["Root-Is-Purelib"] != "true" or \
                not all(tag.endswith("-none-any") for tag in wheel.get_all("Tag", [])):
            raise BuildError(f"Not a pure Python wheel: {record.parent.name}")


def check_plugin(plugin: Path) -> None:
    if (plugin / "bin").exists():
        raise BuildError("A plugin must not have a top-level bin/ folder")


def check_graph_library(package: Path) -> None:
    sys.path.insert(0, str(ROOT / "src"))
    try:
        from linkgraph.render.html import VIS_SHA256
    finally:
        sys.path.pop(0)
    import hashlib

    library = package / "render" / "assets" / "vis-network.min.js"
    if hashlib.sha256(library.read_bytes()).hexdigest() != VIS_SHA256:
        raise BuildError("The graph library does not match its pinned hash")


def _uv(*args: str) -> str:
    done = subprocess.run(["uv", *args], cwd=ROOT, capture_output=True, text=True, check=False)
    if done.returncode:
        raise BuildError(f"uv {args[0]} failed:\n{done.stderr}")
    return done.stdout


def install_libraries(lib: Path, work: Path, online: bool) -> None:
    pins = work / "requirements.txt"
    pins.write_text(_uv("export", "--frozen", "--no-dev", "--no-emit-project"))
    _uv("pip", "install", "--target", str(lib), "--python", sys.executable, "--require-hashes",
        "--no-deps", "--only-binary", ":all:", "--link-mode", "copy",
        *([] if online else ["--offline"]), "-r", str(pins))
    check_pure(lib)
    # Console scripts and install records name paths on this computer.
    shutil.rmtree(lib / "bin", ignore_errors=True)
    (lib / ".lock").unlink(missing_ok=True)
    for info in lib.glob("*.dist-info"):
        for name in (*_INSTALL_RECORDS, "WHEEL"):
            (info / name).unlink(missing_ok=True)


def third_party(lib: Path) -> str:
    rows = ["Third-party software included in Crawl and Graph", ""]
    for info in sorted(lib.glob("*.dist-info")):
        data = email.message_from_string((info / "METADATA").read_text(encoding="utf-8"))
        licence = data["License-Expression"] or "; ".join(
            c.rsplit(" :: ", 1)[-1] for c in data.get_all("Classifier", [])
            if c.startswith("License ::")) or (data["License"] or "see its folder").split("\n")[0]
        rows.append(f"{data['Name']} {data['Version']} - {licence}")
    rows.append("vis-network 9.1.9 - Apache-2.0 OR MIT")
    return "\n".join(rows) + "\n"


def _copy(source: Path, target: Path) -> None:
    shutil.copytree(source, target, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))


def _zip(folder: Path, out: Path, prefix: str = "") -> None:
    """The same input gives the same bytes: sorted entries, one fixed time."""
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                entry = zipfile.ZipInfo(prefix + path.relative_to(folder).as_posix(),
                                        (2020, 1, 1, 0, 0, 0))
                entry.external_attr = 0o100644 << 16
                entry.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(entry, path.read_bytes())


def build(out: Path = ROOT, online: bool = False) -> Path:
    """Write ``out/plugins/crawl-and-graph`` and ``out/dist``. Returns the plugin folder."""
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        plugin = work / NAME
        skill = plugin / "skills" / NAME
        _copy(ROOT / "packaging" / "plugin", plugin)
        _copy(ROOT / "packaging" / "skill", skill)
        lib = skill / "scripts" / "lib"
        install_libraries(lib, work, online)
        notices = third_party(lib)
        _copy(ROOT / "src" / "linkgraph", lib / "linkgraph")
        check_graph_library(lib / "linkgraph")
        check_front_matter((skill / "SKILL.md").read_text(encoding="utf-8"))
        for name in ("LICENSE", "NOTICE"):
            shutil.copy(ROOT / name, plugin / name)
            shutil.copy(ROOT / name, skill / name)
        (plugin / "THIRD_PARTY.txt").write_text(notices, encoding="utf-8")
        (skill / "THIRD_PARTY.txt").write_text(notices, encoding="utf-8")
        json.loads((plugin / ".claude-plugin" / "plugin.json").read_text())
        check_plugin(plugin)

        target = out / PLUGIN
        if target.exists():
            shutil.rmtree(target)      # our own build output only
        _copy(plugin, target)
        dist = out / "dist"
        dist.mkdir(parents=True, exist_ok=True)
        _zip(skill, dist / f"{NAME}.skill", prefix=f"{NAME}/")
        _zip(plugin, dist / f"{NAME}-plugin.zip")
        (dist / "THIRD_PARTY.txt").write_text(notices, encoding="utf-8")
    return out / PLUGIN


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--online", action="store_true", help="let uv download missing libraries")
    args = parser.parse_args()
    try:
        print(build(online=args.online))
    except BuildError as exc:
        print(f"Build failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
