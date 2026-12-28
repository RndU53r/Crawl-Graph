"""PreToolUse hook: ask the user before lg reads new places or shares private pages.

A second layer only. A command can be written so that a text match misses it, and other
Claude surfaces do not run hooks. See docs/threat-model.md section 4.
"""
import json
import re
import sys

LAUNCHER = re.compile(r"lg\.py|linkgraph|(?<![\w.-])lg(?![\w.-])")
GATED = re.compile(r"(?<![\w./-])(crawl|approve|import)(?![\w./-])|--ignore-robots|--include-private")


def gated_words(command):
    """The gated words of a command that runs lg, or an empty list."""
    # Join continued lines and drop quoting, so cr""awl reads as crawl.
    text = re.sub(r"[\"'\\]", "", command.replace("\\\n", ""))
    if not LAUNCHER.search(text):
        return []
    return sorted({match.group(0) for match in GATED.finditer(text)})


def main():
    raw = ""
    try:
        raw = sys.stdin.read()
        words = gated_words(json.loads(raw)["tool_input"]["command"])
        if words:
            json.dump({"hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask",
                "permissionDecisionReason":
                    "crawl-and-graph: this command uses " + ", ".join(words) + ". Check the "
                    "addresses, files and suggestion numbers it names before allowing it.",
            }}, sys.stdout)
        return 0
    except Exception:  # noqa: BLE001 - a broken check must not wave an lg command through
        if LAUNCHER.search(raw):
            sys.stderr.write("crawl-and-graph: the approval check failed, so the command "
                             "was blocked.\n")
            return 2
        return 0


if __name__ == "__main__":
    sys.exit(main())
