"""Optional per-workspace overrides of limits, weights and thresholds."""
import json
from dataclasses import dataclass, field, fields, replace
from pathlib import Path

from .errors import LinkGraphError
from .model import Limits

WEIGHTS = {"relevance": .40, "support": .20, "novelty": .15, "position": .15, "locality": .10}
THRESHOLDS = {"weak_score": .40, "coverage": .80, "coverage_pages": 5, "little_new_pages": 8,
              "gain": .15, "substantive_words": 150}


@dataclass(frozen=True)
class Config:
    limits: Limits = field(default_factory=Limits)
    weights: dict = field(default_factory=lambda: dict(WEIGHTS))
    thresholds: dict = field(default_factory=lambda: dict(THRESHOLDS))


def _bad(message: str) -> LinkGraphError:
    return LinkGraphError("config_error", f"config.json: {message}")


def _numbers(section: str, given, known) -> dict:
    if not isinstance(given, dict):
        raise _bad(f"'{section}' must be an object")
    for key, value in given.items():
        if key not in known:
            raise _bad(f"unknown key '{section}.{key}'")
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            raise _bad(f"'{section}.{key}' must be a number of 0 or more")
    return given


def load(path: Path) -> Config:
    """Load ``path`` if it exists. Unknown keys are an error."""
    if not path.is_file():
        return Config()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise _bad(f"cannot be read ({type(exc).__name__})") from exc
    if not isinstance(data, dict):
        raise _bad("must be an object")
    for key in data:
        if key not in ("limits", "weights", "thresholds"):
            raise _bad(f"unknown key '{key}'")
    defaults = {f.name: f.default for f in fields(Limits)}
    limits = _numbers("limits", data.get("limits", {}), defaults)
    for key, value in limits.items():
        if isinstance(defaults[key], int) and not isinstance(value, int):
            raise _bad(f"'limits.{key}' must be a whole number")
        if key in ("workers", "tries") and value < 1:
            raise _bad(f"'limits.{key}' must be at least 1")
    return Config(
        limits=replace(Limits(), **limits),
        weights=WEIGHTS | _numbers("weights", data.get("weights", {}), WEIGHTS),
        thresholds=THRESHOLDS | _numbers("thresholds", data.get("thresholds", {}), THRESHOLDS),
    )
