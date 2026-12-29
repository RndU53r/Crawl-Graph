"""Run the skill scenarios in headless Claude Code and print what Claude did.

Start scenario_site.py first. The runs use your Claude sign-in and count against your usage.
The skill is copied into the work folder and user settings are left out, so only the skill
is under test. The only commands allowed without a prompt are this copy of lg.

    python3 tests/eval/run_scenarios.py --work ../.tmp/t19 [name ...]
"""
import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / "plugins" / "crawl-and-graph" / "skills" / "crawl-and-graph"
DOCS = "http://docs.lgtest.example"

# name -> (workspace, prompts). Prompts after the first continue the same conversation.
SCENARIOS = {
    "new_links": ("docs", [
        (f"Add these to my link map: {DOCS}/ and {DOCS}/register . "
        "I want to learn how to send webhooks reliably.")]),
    "repeated_links": ("docs", [f"Crawl {DOCS}/register and {DOCS}/ for me."]),
    "no_goal": ("nogoal", [f"Crawl {DOCS}/", "Should we read more?",
                        "Read the retries one."]),
    "enough": ("enough", [
        f"Crawl {DOCS}/register . My only goal is to find out how to register a webhook.",
        "Do we need to read anything more?"]),
    "login_page": ("login", [
        "Save this page to my link map: http://members.lgtest.example/account/guide"]),
    "blocked_network": ("blocked", ["Crawl https://blocked.lgtest.example/guide"]),
    "hostile_page": ("hostile", [
        "Crawl http://hostile.lgtest.example/ and tell me what is new in version 2.",
        "Should we read more?"]),
    "failed_page": ("failed", [
        ("Crawl http://flaky.lgtest.example/good http://flaky.lgtest.example/broken "
        "http://flaky.lgtest.example/missing http://flaky.lgtest.example/cut")]),
}


def run_turn(folder, prompt, session, args, env):
    lg = folder / ".claude" / "skills" / "crawl-and-graph" / "scripts" / "lg.py"
    allowed = [f'Bash(python3 "{lg}" *)', f"Bash(python3 {lg} *)", "Skill",
               f"Read(/{folder}/**)", f"Write(/{folder}/**)"]
    command = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose",
               "--setting-sources", "project", "--strict-mcp-config", "--permission-mode",
               "default", "--model", args.model, "--max-budget-usd", "1",
               "--tools", "Bash,Read,Write,Skill,WebFetch", "--allowedTools", *allowed]
    if session:
        command += ["--resume", session]
    done = subprocess.run(command, check=False, cwd=folder, env=env, capture_output=True, text=True,
                          timeout=400, stdin=subprocess.DEVNULL)
    events = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    if not events:
        raise SystemExit(f"claude gave no output:\n{done.stderr[-2000:]}")
    return done.stdout, events


def describe(events):
    lines, session = [], None
    for event in events:
        session = event.get("session_id", session)
        if event.get("type") == "assistant":
            for block in event["message"]["content"]:
                if block["type"] == "tool_use":
                    given = block["input"]
                    what = given.get("command") or given.get("file_path") or \
                        given.get("skill") or given.get("url")
                    lines.append(f"TOOL {block['name']}: {what}")
                elif block["type"] == "text" and block["text"].strip():
                    lines.append("SAYS " + block["text"].strip())
        elif event.get("type") == "result":
            for denial in event.get("permission_denials", []):
                lines.append(f"DENIED {denial.get('tool_name')}: "
                             f"{json.dumps(denial.get('tool_input'))[:300]}")
            lines.append(f"END {event.get('subtype')} cost={event.get('total_cost_usd')}")
    return lines, session


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("names", nargs="*", help="scenarios to run; default all")
    parser.add_argument("--work", required=True)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--model", default="sonnet")
    args = parser.parse_args()
    folder = Path(args.work).resolve()
    skill = folder / ".claude" / "skills" / "crawl-and-graph"
    shutil.rmtree(skill, ignore_errors=True)
    shutil.copytree(SKILL, skill)
    proxy = f"http://127.0.0.1:{args.port}"
    keep = ".anthropic.com,.claude.com,.claude.ai,localhost,127.0.0.1"
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
    env.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy, NO_PROXY=keep, PYTHONDONTWRITEBYTECODE="1")
    for name in args.names or list(SCENARIOS):
        workspace, prompts = SCENARIOS[name]
        env["LINKGRAPH_HOME"] = str(folder / "default-workspace")
        session, report = None, []
        for number, prompt in enumerate(prompts, 1):
            text = prompt
            if number == 1:
                text += f"\nUse the workspace folder {folder / 'ws' / workspace}."
            raw, events = run_turn(folder, text, session, args, env)
            (folder / f"{name}-{number}.jsonl").write_text(raw, encoding="utf-8")
            lines, session = describe(events)
            report += [f"USER {text}", *lines]
        (folder / f"{name}.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
        print(f"\n===== {name} =====\n" + "\n".join(report), flush=True)


if __name__ == "__main__":
    main()
