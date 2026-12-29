"""Version 1 policy: nothing is read unless the user gave it or approved it."""
import json

from ..model import Node


class SuggestOnlyPolicy:
    def __init__(self, store):
        self.store = store

    def may_fetch(self, node: Node) -> bool:
        source = self.store.source(node.source_id)
        if json.loads(source.get("config_json") or "{}").get("inactive"):
            return False                      # imported folders and repositories
        if node.origin == "user" or self.store.has_approved_suggestion(node.node_id):
            return True
        return node.origin == "container" and source.get("kind") in ("folder", "repo")
