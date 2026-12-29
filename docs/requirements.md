# Requirements and agreed decisions

Stage 1, approved 28 December 2026. The detailed behaviour is in [plan/LOW_LEVEL_DESIGN.md](plan/LOW_LEVEL_DESIGN.md); [architecture.md](architecture.md) records every change to it.

## Functional

| ID | Requirement |
|---|---|
| F1 | Read web pages (HTML, Markdown, text, JSON, PDF), local folders and code repositories |
| F2 | Accept content Claude read another way (`ingest`), for login pages and blocked networks |
| F3 | Save one Markdown note per page, with wikilinks between pages already read |
| F4 | Remember pages, links and link history; repeat runs fetch nothing |
| F5 | Produce `graph.json` and a single offline `graph.html` |
| F6 | Give a verdict and ranked links with reasons; accept Claude's checked judgement |
| F7 | Fetch only what the user gave or approved |
| F8 | Command line with one JSON object per command; export, import, forget, doctor |
| F9 | Claude Code plugin with a skill, installable without extra steps |

## Quality

| ID | Requirement |
|---|---|
| Q-SEC | Crawled content is data; inputs validated; file access confined; least privilege; no secrets in code or logs; pinned dependencies; OWASP ASVS 5.0.0 where applicable |
| Q-REL | Explicit errors, timeouts, bounded resources, deterministic output, safe re-runs |
| Q-EXT | New sources and output formats without changing core logic |
| Q-COMP | No placeholders or untested paths presented as done |
| Q-TEST | Unit, integration and security tests, including hostile input |
| Q-DOC | `/docs`: architecture, developer, administrator and user guides, with Mermaid, checked against the code |

## Agreed decisions

| Topic | Decision |
|---|---|
| Source of truth | The link-graph plan in [plan/](plan/README.md). The earlier link-atlas plan is background only |
| Names | Plugin and skill `crawl-and-graph`; Python package `linkgraph`; command `lg` |
| Approval hook | Claude Code `PreToolUse` hook for `crawl` and `approve`, as a second layer |
| Plan defects | Fixes D1 to D12 accepted |
| Scope | Tasks T01 to T19. T21 (MCP) out. T20 needs the owner on each Claude surface |
| Checkpoint | Stop after the first usable version (M3) to try real links |
| Installation | The built plugin, with its libraries, is committed to the repository |
| Python | 3.11 and later; `uv` may download CPython 3.11 for testing |
| Development tools | pytest, jsonschema, Playwright, ruff, bandit, pip-audit. Not shipped |
| Working folder | Caches and test files stay inside the project folder. Ask before installing into `~/.claude` |
| Default workspace for users | `~/LinkGraph` |

## Assumptions

| ID | Assumption |
|---|---|
| A1 | `plan/contracts/` is binding except where architecture.md records a change |
| A2 | Apache-2.0 |
| A3 | One skill in one plugin, with a marketplace file for installing from GitHub |
| A4 | Runtime packages are pinned exactly, with SHA-256 hashes |
| A5 | Identical input gives identical bytes; times in views come from stored data, not the clock |
| A6 | A folder input may not be `/` or the home directory itself |
| A7 | The function reference is generated from docstrings, and a test fails when it is stale |
| A8 | macOS and Linux are supported. Windows is not in the plan and is untested |
