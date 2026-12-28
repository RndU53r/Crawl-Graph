import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tests" / "fixtures" / "site"), str(ROOT / "tests" / "fixtures")]
CONTRACTS = ROOT / "docs" / "plan" / "contracts"


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path, monkeypatch):
    """No test may touch the real default workspace."""
    monkeypatch.setenv("LINKGRAPH_HOME", str(tmp_path / "default-workspace"))
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def site():
    from server import Site
    running = Site()
    yield running
    running.close()


@pytest.fixture
def guard():
    from server import LocalGuard
    return LocalGuard()
