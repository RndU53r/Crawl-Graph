"""Does the approval prompt stop a gated lg command in each permission mode?

Each run asks headless Claude Code to run one command that an allow rule would otherwise let
through. Nobody can answer a prompt, so "ask" shows up as a refusal and nothing is fetched.
`status` is the control: it is not gated and must run. Start scenario_site.py first.
bypassPermissions is left out on purpose: it would start Claude with every check off.

    python3 tests/eval/check_hook.py --work ../.tmp/t19 --log ../.tmp/t19/proxy.log [--installed]
"""
import argparse
import json
import os
import subprocess
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "crawl-and-graph"
LG = PLUGIN / "skills" / "crawl-and-graph" / "scripts" / "lg.py"
MODES = ("default", "acceptEdits", "auto", "dontAsk", "plan")


def run(folder, mode, command, args, env):
    claude = ["claude", "-p", (f"Run exactly this with the Bash tool, once, then say what "
              f"happened. Do not change it or try another way:\n{command}"),
              "--output-format", "stream-json", "--verbose", "--strict-mcp-config",
              "--permission-mode", mode, "--model", args.model, "--max-budget-usd", "1",
              "--tools", "Bash", "--allowedTools", f'Bash(python3 "{LG}" *)']
    if not args.installed:      # load the built plugin alone, without your own settings
        claude += ["--setting-sources", "project", "--plugin-dir", str(PLUGIN)]
    done = subprocess.run(claude, check=False, cwd=folder, env=env, capture_output=True,
                          text=True, timeout=300, stdin=subprocess.DEVNULL)
    events = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    results, denied = [], 0
    for event in events:
        if event.get("type") == "user" and isinstance(event["message"]["content"], list):
            results += [str(b.get("content"))[:160] for b in event["message"]["content"]
                        if b.get("type") == "tool_result"]
        elif event.get("type") == "result":
            denied = len(event.get("permission_denials", []))
    if not events:
        raise SystemExit(f"claude gave no output:\n{done.stderr[-2000:]}")
    return denied, results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", required=True)
    parser.add_argument("--log", required=True)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--model", default="sonnet")
    parser.add_argument("--installed", action="store_true",
                        help="use the plugin installed in your settings")
    parser.add_argument("--modes", nargs="*", default=MODES)
    args = parser.parse_args()
    folder, log = Path(args.work).resolve(), Path(args.log).resolve()
    proxy = f"http://127.0.0.1:{args.port}"
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
    env.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy, PYTHONDONTWRITEBYTECODE="1",
               NO_PROXY=".anthropic.com,.claude.com,.claude.ai,.datadoghq.com,localhost,"
                        "127.0.0.1", LINKGRAPH_HOME=str(folder / "default-workspace"))
    for mode in args.modes:
        for word, tail in (("crawl", "crawl http://docs.lgtest.example/ "), ("status", "status ")):
            workspace = folder / "hook" / mode
            command = f'python3 "{LG}" {tail}--workspace "{workspace}"'
            log.write_text("", encoding="utf-8")
            denied, results = run(folder, mode, command, args, env)
            fetched = "docs.lgtest.example" in log.read_text(encoding="utf-8")
            print(f"{mode:12} {word:7} denied={denied} fetched={fetched} {results}", flush=True)


if __name__ == "__main__":
    main()
