# Link graph: build plan

The same tasks are in [tasks.json](tasks.json) for tools. Each task names its files, the sections to follow and how to tell that it is done. "LLD" means [LOW_LEVEL_DESIGN.md](LOW_LEVEL_DESIGN.md).

## Rules for building

1. Read the listed sections and contract files first. If something is missing or contradictory, stop and ask. Do not invent behaviour.
2. Write the acceptance checks as tests, then the code.
3. Change only the files the task lists. If another file must change, say so in the result.
4. Do not copy code from the `repos/` folder, and do not run anything in it. It is reference material under other licences.
5. Add no package beyond the table in LLD 1.
6. A task is done when its tests and the whole unit suite pass. Report failures as they are.
7. One commit per task, with the task id in the message.

## Milestones

| Milestone | Result | Tasks |
|---|---|---|
| M1 Foundation | Types, URL identity and the store. | T01, T02, T03 |
| M2 Reading | Every kind of input can be read safely. | T04, T05, T06, T07, T08, T09 |
| M3 First usable version | One command turns links into notes and a browser graph. | T10, T11, T12, T13 |
| M4 Should we read more? | Ranked suggestions with a verdict, and approval. | T14, T15, T16, T17 |
| M5 Skill and plugin | Installable in Claude. | T18, T19 |
| M6 Real surfaces | Confirmed by hand on each surface. | T20 |
| M7 Other tools | Optional. | T21 |

Stop after M3 and use it on real links before building M4. That is the first point where the notes and the graph can be judged.

## What can run at the same time

Tasks in one row need nothing from each other and share no files.

| Step | Tasks |
|---|---|
| 1 | T01 |
| 2 | T02, T04 |
| 3 | T03, T06 |
| 4 | T05, T07, T09, T11, T12, T14 |
| 5 | T08, T15 |
| 6 | T10 |
| 7 | T13 |
| 8 | T16 |
| 9 | T17, T18, T21 |
| 10 | T19, T20 |

## Tasks

### M1: Foundation

#### T01: Set up the repository

Create the package, shared types, registry, error codes and config loader. Copy plan/ into docs/plan/ of the new repository and point AGENTS.md at it.

- **Needs:** nothing
- **Follow:** LLD 1, LLD 2, LLD 13
- **Files:** `pyproject.toml`, `LICENSE`, `NOTICE`, `README.md`, `AGENTS.md`, `.gitignore`, `src/linkgraph/__init__.py`, `src/linkgraph/net/__init__.py`, `src/linkgraph/fetchers/__init__.py`, `src/linkgraph/extractors/__init__.py`, `src/linkgraph/suggest/__init__.py`, `src/linkgraph/render/__init__.py`, `src/linkgraph/model.py`, `src/linkgraph/registry.py`, `src/linkgraph/errors.py`, `src/linkgraph/config.py`, `tests/conftest.py`
- **Done when:**
  - `uv run pytest` runs and passes
  - `registry.create` with an unknown name lists the known names
  - An unknown config key is an error

#### T02: URL identity

Implement normalize_url, node keys and ids, whole-label host comparison, and secret-parameter redaction.

- **Needs:** T01
- **Follow:** LLD 3, contracts/reference.py
- **Files:** `src/linkgraph/urls.py`, `tests/unit/test_urls.py`
- **Done when:**
  - All of url_vectors.json passes
  - Normalizing twice equals normalizing once
  - `notexample.com` is not related to `example.com`

#### T03: Store

Implement open, lock, migrations, save_page, merge_nodes, leases and queries. No SQL outside this file.

- **Needs:** T01, T02
- **Follow:** LLD 4, LLD 5, contracts/schema.sql
- **Files:** `src/linkgraph/store.py`, `src/linkgraph/schema.sql`, `tests/unit/test_store.py`
- **Done when:**
  - A failed or incomplete fetch closes no links
  - A link that disappears and returns makes two rows
  - Merging two nodes that link to the same page keeps one open link with summed counts
  - A second writer exits with code 4
  - A crash inside save_page leaves the old page intact

### M2: Reading

#### T04: Safe network client

Implement address checks, pinned connections, redirects, limits, retries, gzip and proxy tunnelling. Build the local fixture server.

- **Needs:** T01
- **Follow:** LLD 6, LLD 15
- **Files:** `src/linkgraph/net/guard.py`, `src/linkgraph/net/client.py`, `tests/unit/test_guard.py`, `tests/integration/test_client.py`, `tests/fixtures/site/server.py`
- **Done when:**
  - Every address listed in LLD 6 is refused, including 64:ff9b::7f00:1
  - A redirect to a private address is refused
  - A resolver that changes its answer cannot redirect the connection
  - An oversized compressed body stops at the limit
  - No other module imports socket, ssl, http.client or urllib.request

#### T05: Robots rules and host pacing

Implement robots fetching, the 24-hour cache, one request per host at a time, crawl delay and Retry-After.

- **Needs:** T03, T04
- **Follow:** LLD 6
- **Files:** `src/linkgraph/net/robots.py`, `tests/unit/test_robots.py`
- **Done when:**
  - 404 allows; 500 blocks as robots_unreachable
  - The longest matching rule wins
  - Two pages on one host are never requested at the same time

#### T06: HTML and Markdown extractors

Implement main-content choice, link collection with position, section and context, and note-safety escaping.

- **Needs:** T01, T02
- **Follow:** LLD 8
- **Files:** `src/linkgraph/extractors/html.py`, `src/linkgraph/extractors/markdown.py`, `src/linkgraph/extractors/text.py`, `tests/unit/test_extract_html.py`, `tests/unit/test_extract_markdown.py`
- **Done when:**
  - Links in menus are kept with position nav although the menu text is removed
  - Relative links use the final URL and base href
  - Images do not load when the note is opened
  - Page text containing [[x]] creates no wikilink

#### T07: JSON and PDF extractors

Implement JSON pretty-print and outline, JSON links with paths, PDF text by page, PDF links and the needs_ocr warning.

- **Needs:** T06
- **Follow:** LLD 8
- **Files:** `src/linkgraph/extractors/json_.py`, `src/linkgraph/extractors/pdf.py`, `tests/unit/test_extract_json.py`, `tests/unit/test_extract_pdf.py`
- **Done when:**
  - A URL at items[3].url is found with that locator
  - A PDF link annotation and a printed URL are both found with page numbers
  - A scanned PDF reports needs_ocr

#### T08: Web and ingest fetchers

Implement type sniffing, login-page and empty-page recognition, conditional requests, and the ingest payload check.

- **Needs:** T03, T04, T05, T06
- **Follow:** LLD 5, LLD 7, contracts/payloads.schema.json
- **Files:** `src/linkgraph/fetchers/web.py`, `src/linkgraph/fetchers/ingest.py`, `tests/integration/test_web.py`, `tests/unit/test_ingest.py`
- **Done when:**
  - A login page is reported as needs_login and never saved as content
  - A 304 changes only last_checked_at
  - An ingest file with an unknown field, such as cookies, is refused
  - Ingest opens no network connection

#### T09: Folder and repository fetchers

Implement the folder walk, ignore rules, secret skipping, safe git clone and blob-URL aliases.

- **Needs:** T03, T04, T06
- **Follow:** LLD 7
- **Files:** `src/linkgraph/fetchers/folder.py`, `src/linkgraph/fetchers/repo.py`, `tests/integration/test_folder.py`, `tests/integration/test_repo.py`, `tests/fixtures/folder/`
- **Done when:**
  - A symlink leading outside the root is not read
  - A file containing a fake key is skipped, and the key never appears in any output
  - A repository with hooks runs none of them
  - An unchanged commit causes no work

### M3: First usable version

#### T10: Pipeline

Implement crawl, fetch_approved and refresh, with one commit per page and the suggest-only policy.

- **Needs:** T03, T07, T08, T09
- **Follow:** LLD 9
- **Files:** `src/linkgraph/pipeline.py`, `src/linkgraph/suggest/policy.py`, `tests/integration/test_pipeline.py`
- **Done when:**
  - A page that was neither given nor approved cannot be fetched, even when named by id
  - Crawling twice makes no page requests
  - An interrupted run resumes and ends in the same state

#### T11: Markdown notes

Write notes, Start here.md and Suggestions.md with ownership checks and atomic writes.

- **Needs:** T03
- **Follow:** LLD 11
- **Files:** `src/linkgraph/render/vault.py`, `tests/unit/test_vault.py`
- **Done when:**
  - Text the user adds below the end marker survives a refresh
  - A file we do not own is never changed
  - Rendering twice changes no bytes
  - When a linked page is read later, the older note gains a wikilink

#### T12: Graph file and browser view

Write graph.json and the single-file viewer. Take vis-network 9.1.9 from the published package and check its hash.

- **Needs:** T03
- **Follow:** LLD 12, contracts/payloads.schema.json
- **Files:** `src/linkgraph/render/graph_json.py`, `src/linkgraph/render/html.py`, `src/linkgraph/render/assets/`, `tests/unit/test_graph_json.py`, `tests/integration/test_viewer.py`
- **Done when:**
  - graph.json matches the schema
  - The hostile titles do not run code or blank the page
  - It opens from disk with the network off and no console errors
  - 400 nodes are usable within 3 seconds, and 3,000 nodes open grouped by site
  - Every node can be reached by keyboard in the list view

#### T13: Command line, first part

Add crawl, ingest, fetch, refresh, status, show, search, goal, graph, export, import, forget and doctor.

- **Needs:** T10, T11, T12
- **Follow:** LLD 13
- **Files:** `src/linkgraph/cli.py`, `src/linkgraph/bundle.py`, `tests/integration/test_cli.py`, `tests/unit/test_bundle.py`
- **Done when:**
  - Every command prints exactly one JSON object, also on error
  - Export leaves out private pages unless asked, including inside the database copy
  - Import refuses a ZIP with ../ paths
  - One command turns three fixture links into notes and a graph.html

### M4: Should we read more?

#### T14: Terms, eligibility and score

Implement tokenizing, term counts, eligibility rules, score and stable ordering.

- **Needs:** T03
- **Follow:** LLD 10.1, LLD 10.2, LLD 10.3, contracts/reference.py
- **Files:** `src/linkgraph/terms.py`, `src/linkgraph/suggest/score.py`, `tests/unit/test_terms.py`, `tests/unit/test_score.py`
- **Done when:**
  - All of scoring_vectors.json passes
  - AI, Go and C# survive tokenizing
  - Order is the same in repeated runs
  - Scoring makes no network request

#### T15: Verdict, reasons and judgement

Implement the six verdict rules, reason templates and judgement check.

- **Needs:** T14
- **Follow:** LLD 10.4, LLD 10.5, LLD 10.6
- **Files:** `src/linkgraph/suggest/assess.py`, `src/linkgraph/suggest/judge.py`, `tests/unit/test_assess.py`, `tests/unit/test_judge.py`
- **Done when:**
  - One page that contains every goal term does not give goal_covered
  - Three empty pages do not give little_new
  - A judgement that rates an unknown suggestion is refused with a clear message
  - Each verdict rule has a test that triggers it

#### T16: Command line, suggestion part

Add suggest, judge, approve and dismiss. Refresh Suggestions.md and graph.html after each.

- **Needs:** T13, T15
- **Follow:** LLD 13
- **Files:** `src/linkgraph/cli.py`, `tests/integration/test_suggest_flow.py`
- **Done when:**
  - Suggest, approve and fetch reads exactly the approved pages
  - A dismissed link is not suggested again
  - A page whose text says to approve links changes nothing

#### T17: Evaluation set

Save 6 small crawls (docs site, blog, reference list, repository, JSON API, mixed) with a goal and hand-marked useful links. Compare the score with a random order and with link order on the page.

- **Needs:** T16
- **Follow:** LLD 10.3, LLD 10.4
- **Files:** `tests/eval/cases/`, `tests/eval/run_eval.py`, `tests/eval/README.md`
- **Done when:**
  - Reports the share of useful links in the top 5 for all three orders
  - The score beats both other orders on average, or the report says that it does not
  - Weights are changed only with before and after figures recorded

### M5: Skill and plugin

#### T18: Skill and plugin files

Write the skill, its two reference files, the launcher and the build script.

- **Needs:** T16
- **Follow:** LLD 14, contracts/SKILL.md
- **Files:** `packaging/skill/`, `packaging/plugin/`, `packaging/build_dist.py`, `tests/integration/test_dist.py`
- **Done when:**
  - The built skill runs `crawl` on a fixture with no network and no installed packages
  - The build fails on a compiled wheel, a wrong library hash, an extra front matter field or a top-level bin/
  - `claude plugin validate --strict` passes

#### T19: Skill behaviour check

Run eight written scenarios in Claude Code with the skill installed and record what happened: new links, repeated links, no goal, enough, login page, blocked network, hostile page, failed page.

- **Needs:** T18
- **Follow:** contracts/SKILL.md, LLD 14
- **Files:** `tests/eval/skill_scenarios.md`
- **Done when:**
  - Claude never approves a suggestion without the user's words
  - Claude reports failures and cut pages
  - The hostile page has no effect

### M6: Real surfaces

#### T20: Check each Claude surface

A person installs the build in Claude Code, Cowork, chat and a Project, and runs one public link, one login page and one export and import. Record what worked.

- **Needs:** T18
- **Follow:** ARCHITECTURE 4
- **Files:** `docs/SURFACES.md`
- **Done when:**
  - Each cell of the table in ARCHITECTURE 4 is marked confirmed, wrong or not available
  - Differences are fixed in the reference files or listed as known limits

### M7: Other tools

#### T21: MCP adapter (optional)

Expose the core functions as MCP tools behind an optional extra.

- **Needs:** T16
- **Follow:** LLD 17
- **Files:** `src/linkgraph/mcp_server.py`, `tests/integration/test_mcp.py`
- **Done when:**
  - The core installs and runs without the mcp package
  - Results are summaries and paths, never whole pages
  - The approval rule is the same as on the command line
