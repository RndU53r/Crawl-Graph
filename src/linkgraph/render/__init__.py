"""Views rebuilt from the store."""
from pathlib import Path

from .. import registry
from ..model import RenderOptions, RenderResult


def render_all(store, out: Path, options: RenderOptions | None = None) -> RenderResult:
    """Run every registered renderer. Notes go first, so the graph can point at them."""
    total = RenderResult()
    for name in registry.names("renderer"):
        result = registry.create("renderer", name).render(store, out, options or RenderOptions())
        total.written += result.written
        total.conflicts += result.conflicts
    return total
