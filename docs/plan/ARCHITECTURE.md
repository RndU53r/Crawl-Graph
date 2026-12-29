# Link graph: architecture

Status: proposed, 28 December 2026. Working name: `link-graph`.

This file explains what the system is and why it is shaped this way. [LOW_LEVEL_DESIGN.md](LOW_LEVEL_DESIGN.md) says exactly how each part behaves. [BUILD_PLAN.md](BUILD_PLAN.md) splits the work into tasks.

## 1. What it does

You give Claude links, files or folders. It reads each one, saves it as a Markdown note, records what links to what, and remembers it for next time. It then tells you whether reading more is worthwhile and which links to read, and waits for your answer.

| Requirement | Source | How it is met |
|---|---|---|
| Read public HTML, articles, JSON, PDFs, code repositories and local folders | Owner, 27 Dec | One fetcher per place, one extractor per format |
| Read pages that need a login | Owner, 27 Dec | Claude reads them in the user's own signed-in Chrome and hands over the text. The tool never sees a password |
| Remember what was parsed before | Owner, first message | SQLite store keyed on a cleaned-up URL plus a content hash |
| Show the graph in a browser without Obsidian | Owner, 27 Dec | One self-contained `graph.html` |
| Also work across Markdown files in Obsidian | Owner, first message | One note per page with wikilinks between read pages |
| Say whether to crawl further | Owner, first message | `suggest` returns a verdict, what is missing, and ranked links with reasons |
| Suggest only, never follow links alone | Owner, 27 Dec | Code refuses to fetch a link that was not given or approved |
| Work in Claude Code, Cowork, chat and Projects | Owner, first message | A standard skill that carries its own dependencies, also packed as a plugin |
| Extend to other tools later | Owner, first message | A command-line core with a stable JSON contract; adapters stay thin |
| Our own repo, improving on the reviewed ones | Owner, 27 Dec | New code. Section 7 lists what is borrowed and what is fixed |

**Not in version 1:** automatic crawling, embeddings, entity and relation extraction, a hosted service, scheduled re-crawls, OCR, and logging in on the user's behalf.

## 2. The parts

```mermaid
flowchart LR
  user([User]) --> host[Claude or another AI tool]
  host -->|skill instructions| cli[lg command line]
  host -.->|optional| mcp[MCP adapter]
  mcp --> core
  cli --> core
  subgraph core[linkgraph Python package]
    pipe[Pipeline] --> fetch[Fetchers: web, folder, repo, ingest]
    pipe --> extract[Extractors: HTML, Markdown, JSON, PDF, text]
    pipe --> store[(SQLite store)]
    sug[Suggest: score, assess, judge] --> store
    render[Renderers] --> store
  end
  fetch --> web[(Web, disk, git)]
  render --> notes[Markdown notes]
  render --> html[graph.html]
  render --> json[graph.json]
  chrome[User's signed-in Chrome] -->|text read by Claude| host
```

- **The core decides and remembers.** It has no AI calls and needs no API key.
- **Claude does the judging.** It reads notes, says what the goal still lacks, and rates the suggested links. The core checks the shape of that answer and stores it.
- **SQLite is the truth.** Notes, `graph.json` and `graph.html` are views that can be rebuilt from it at any time.

## 3. The main flow

```mermaid
sequenceDiagram
  actor U as User
  participant C as Claude
  participant L as lg
  U->>C: Read these links, I want to learn X
  C->>L: crawl URLs --goal X
  L->>L: skip what is already read, fetch the rest, save notes, build graph
  L-->>C: read 4, known 1, needs help 1 (login)
  C->>C: open the login page in the user's Chrome and read it
  C->>L: ingest the text and links
  C->>L: suggest
  L-->>C: verdict, missing topics, ranked links with reasons
  C->>L: judge (Claude's ratings, format checked)
  C->>U: Still missing A and B. These six links look best. Which ones?
  U->>C: 1 and 3
  C->>L: approve S12 S15, then fetch
  L->>L: read exactly those two
  C->>U: What was read, and the updated graph
```

## 4. Where it runs

Claude's chat and Cowork are being merged, and newer sessions run in Anthropic's cloud. Only local Claude Code has an open network, a lasting disk and local tools all at once. The design therefore never assumes that the script can reach the web itself: every surface can fall back to Claude reading the page and passing it in through `ingest`.

| | Claude Code on the Mac | Cowork | Chat and Projects |
|---|---|---|---|
| Install | Plugin, or skill folder | Plugin or skill upload | Skill upload |
| Public pages | Script fetches | Script if the site is allowed in network settings, otherwise `ingest` | Same as Cowork |
| Login pages | Claude in Chrome, then `ingest` | Claude in Chrome, then `ingest` | Desktop chat with Chrome turned on. Not confirmed for Projects |
| Local folders | Direct | Connected folders while Desktop is open | Upload a ZIP |
| Code repositories | `git clone` | GitHub by default; other hosts must be allowed | GitHub by default |
| Memory between sessions | Yes, in the workspace folder | Yes, if the workspace is in a connected folder | Export a ZIP and upload it next time |
| Graph | Opens in any browser | Opens in any browser, or shown as an artifact | Shown as an artifact |

Sources for each cell are in research notes that are not part of this repository. Three points could not be confirmed from documentation and are tested first in milestone 6: uploading the plugin to chat, Chrome tools inside Cowork, and a local MCP server in a cloud Cowork task.

## 5. Decisions

### ADR-1: Write a small engine instead of building on Crawl4AI

**Context.** Crawl4AI is the most capable crawler reviewed. This tool must install inside a chat sandbox, keep every link it sees, and be safe to point at arbitrary URLs.

| Option | For | Against |
|---|---|---|
| **A. Own engine (chosen)** | Seven small pure-Python packages that can ship inside the skill; full link history; one guarded network path | No JavaScript rendering of its own; more code to own |
| B. Depend on Crawl4AI | Browser rendering, many extras | About 32 direct dependencies and two Chromium installs; keeps one parent per page and drops links to visited pages; no protection against private addresses; an added attribution clause in its licence |
| C. Extend markdown-crawler | Very small, MIT | The command line strips all links, filenames collide silently, and it has no memory or robots support |

**Consequences.** Pages that render only with JavaScript need Claude's browser or a later Crawl4AI adapter. The fetcher interface leaves room for that.

### ADR-2: A command-line core inside a standard skill, packed as a plugin

| Option | For | Against |
|---|---|---|
| **A. Command line plus skill (chosen)** | Runs on every Claude surface and in other tools that support the Agent Skills format | Each surface needs its own installation check |
| B. MCP server first | Typed tools | Local servers do not run in chat, and a cloud Cowork task may not reach one |
| C. Instructions only, no code | Trivial to install | No reliable memory, scoring or safety |

**Consequences.** The skill uses only the standard front matter fields, because claude.ai rejects others. The plugin has no top-level `bin/` folder, because chat and Cowork refuse those. It relies on no hooks, because chat ignores them. MCP comes later as one thin file.

### ADR-3: SQLite as the truth, files as views

| Option | For | Against |
|---|---|---|
| **A. SQLite (chosen)** | In Python's standard library; safe updates; easy history queries | Not readable by eye |
| B. Only Markdown and JSON files | Readable, easy to sync | Crashes and parallel runs corrupt state; slow at a few thousand pages |
| C. Graph database | Rich queries | Needs a server, which no chat sandbox offers |

**Consequences.** The store uses the rollback journal rather than write-ahead logging, because write-ahead logging needs shared memory that mounted folders may not provide. A lock file keeps one writer at a time.

### ADR-4: Suggest and wait

Owner chose this. The rule lives in code, not only in the instructions: `fetch` accepts only pages the user gave or whose suggestion was approved. A page cannot talk Claude into a crawl loop, because each round needs a new approval.

**Consequences.** More back and forth. Grouped approval and a clear reason per link keep that light. An automatic mode could later sit behind the same policy interface with hard limits.

### ADR-5: One offline HTML file for the graph

| Option | For | Against |
|---|---|---|
| **A. One file with everything inside (chosen)** | Opens with a double-click, works offline, can be shared | Buttons cannot run the crawler |
| B. HTML that loads a neighbouring JSON file | Smaller files | Chrome blocks it when opened from disk (tested) |
| C. Local web server | Buttons can act | Something to keep running and to secure; not available in chat |

**Consequences.** Selecting suggestions in the page copies a sentence such as "Approve link-graph suggestions S12 and S15" to paste to Claude.

I tested this choice in headless Chrome with a page title written to break out of the script. The page stayed intact and the injected code did not run. Layout took 1.4 seconds for 300 pages, 14 seconds for 2,000 and 21 seconds for 3,000. Above 400 pages the view must therefore start grouped by site.

### ADR-6: No embeddings and no API key

Ranking uses words, link position and the graph itself, so each score can be explained in one line. Claude adds judgement on top. Embeddings would need a model download or a key, and neither suits chat.

**Consequences.** Word matching misses synonyms. Claude's rating step is there to catch those. The scorer is replaceable.

### ADR-7: Logins stay in the user's browser

Owner suggested either the Chrome extension or supplying a login. The extension route is chosen because Claude must not handle passwords, and saved session files are as sensitive as passwords. Crawl4AI's equivalent file is unencrypted by its own description.

**Consequences.** Login pages are read one at a time with Claude present. Their notes are marked private and are left out of shared exports unless the user asks for them.

## 6. Extension points

Each is a small registry: a name mapped to a constructor, loaded only when used.

| Interface | Version 1 | Later |
|---|---|---|
| Fetcher | web, folder, repo, ingest | Crawl4AI browser, Google Drive, Notion |
| Extractor | HTML, Markdown, text, JSON, PDF | Office files, OCR, feeds |
| Policy | suggest only | bounded automatic |
| Scorer | word and graph signals | embeddings |
| Renderer | notes, graph.json, graph.html | canvas, GraphML, Graphify export |
| Host adapter | skill, plugin | MCP server, Codex, Gemini CLI, Cursor |

## 7. What the nine repositories contributed

Commits are listed in [README.md](README.md). File and line evidence is in research notes that are not part of this repository.

| Repository | Borrowed idea | Weakness this design fixes |
|---|---|---|
| [Crawl4AI](https://github.com/unclecode/crawl4ai) 0.9.7, Apache-2.0 plus attribution clause | Best-first ordering; storing ETag and Last-Modified; the server's rule of checking and pinning the network address | Its default stop rule can end after one page, since a single page scores 1.0 for consistency. `notexample.com` counts as part of `example.com`. Robots rules are off by default |
| [Graphify](https://github.com/Graphify-Labs/graphify) 0.9.135, Apache-2.0 | Safe embedding of data in HTML; never overwriting files it does not own; reporting every skipped file; skipping secret files | Fetches one URL and follows nothing. Web links never become graph edges. Cuts pages at 12,000 characters without saying so |
| [markdown-crawler](https://github.com/paulpierre/markdown-crawler) 0.0.9, MIT | One Markdown file per page | Two pages can map to one filename, and the second is dropped silently |
| [code-review-graph](https://github.com/RndU53r/code-review-graph) 2.4.0.1, MIT | Keeping links whose target is not yet read, which becomes the suggestion queue; brief and full detail levels | Its Obsidian export overwrites notes with the same name |
| [knowledge_graph](https://github.com/rahulnyk/knowledge_graph) 0.1.0, MIT | Weak edges between concepts on the same page (later layer) | Notebook demo with no updating |
| [GraphRAG](https://github.com/microsoft/graphrag) 3.3.0, MIT | The registry pattern; expanding only branches rated relevant | Detects new titles but not changed pages. Its README says it is largely in maintenance mode |
| [Graphiti](https://github.com/getzep/graphiti) 1.0.1, Apache-2.0 | Closing outdated edges instead of deleting them | Needs an AI model and a graph database; here a comparison of link lists does the job |
| [ai-knowledge-graph](https://github.com/robert-mcdermott/ai-knowledge-graph) 0.13.0, Apache-2.0 | Offline graph page with the library embedded; claims tied to evidence (later layer) | Its web reader discards links |
| [Knowledge Graph of Thoughts](https://github.com/spcl/knowledge-graph-of-thoughts) 1.1.0, BSD-style with mixed third-party code | Asking "what is missing?" before gathering more | Doubt always means "gather more", it has no "nothing new" stop, and at the limit it may guess |

No source is copied in version 1 apart from the vis-network library, which is dual licensed Apache-2.0 or MIT. If code is copied later, keep that project's licence and notices.

## 8. Main risks

| Risk | Response |
|---|---|
| A page contains instructions aimed at Claude | Page text is treated as data, only the user can approve, and there is a test page for this |
| Someone supplies a URL that points into the private network | One guarded client for every request. It checks and pins the address and re-checks every redirect |
| Scores are poorly tuned | Weights and limits are starting guesses. They live in one config file and are measured against a labelled set in task T17 |
| A cloud sandbox blocks the web | `ingest` works with no network, and the package needs no installs |
| Claude surfaces change | Core and packaging are separate. Milestone 6 checks each surface by hand |
| Sites forbid automated reading | Robots rules are on by default, one request at a time per site, and an honest user agent |
