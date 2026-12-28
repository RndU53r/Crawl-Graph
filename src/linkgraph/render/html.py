"""graph.html: one file that opens from disk with the network off."""
import base64
import hashlib
import json
from functools import lru_cache
from pathlib import Path

from ..errors import LinkGraphError
from ..model import RenderOptions, RenderResult
from .common import inside, write_atomic
from .graph_json import build

ASSETS = Path(__file__).parent / "assets"
VIS_SHA256 = "f6ee3a6560dd2bc7fce0b08149a30f2111e78255c5bb677e02c6517acc770379"


@lru_cache(maxsize=None)
def _asset(name: str) -> str:
    data = (ASSETS / name).read_bytes()
    if name == "vis-network.min.js" and hashlib.sha256(data).hexdigest() != VIS_SHA256:
        raise LinkGraphError("asset_changed", "The graph library does not match its pinned hash")
    text = data.decode("utf-8")
    if "</script" in text.lower():
        raise LinkGraphError("asset_changed", f"{name} cannot be inlined")
    return text


def _script_hash(text: str) -> str:
    return "'sha256-" + base64.b64encode(hashlib.sha256(text.encode()).digest()).decode() + "'"


def page(graph: dict) -> str:
    """Only the two shipped scripts may run: the policy lists their hashes."""
    library, viewer, style = (_asset("vis-network.min.js"), _asset("viewer.js"),
                              _asset("viewer.css"))
    policy = ("default-src 'none'; "
              f"script-src {_script_hash(library)} {_script_hash(viewer)}; "
              "style-src 'unsafe-inline'; img-src data:; connect-src 'none'; "
              "base-uri 'none'; form-action 'none'")
    data = json.dumps(graph, ensure_ascii=False, sort_keys=True).replace("<", "\\u003c")
    return (f'<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            f'<meta http-equiv="Content-Security-Policy" content="{policy}">\n'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            f'<title>Link graph</title>\n<style>{style}</style>\n</head>\n<body>\n'
            f'<div id="app"></div>\n'
            f'<script type="application/json" id="graph-data">{data}</script>\n'
            f'<script>{library}</script>\n<script>{viewer}</script>\n</body>\n</html>\n')


class HtmlRenderer:
    name = "html"

    def render(self, store, out: Path, options: RenderOptions) -> RenderResult:
        path = inside(out, "graph.html")
        result = RenderResult()
        if write_atomic(path, page(build(store, options))):
            result.written.append(path)
        return result
