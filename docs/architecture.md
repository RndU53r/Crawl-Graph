# Architecture

Status: Stage 2 design, 28 December 2026. **Nothing described here is built yet.** Function names are the planned interface.

This document covers structure, data flow and decisions. Exact behaviour is in [plan/LOW_LEVEL_DESIGN.md](plan/LOW_LEVEL_DESIGN.md), and risks are in [threat-model.md](threat-model.md). Where this document and the plan differ, section 9 lists the change.

## 1. Purpose

A user gives Claude links, files or folders. The tool reads each one, saves it as a Markdown note, records what links to what, and remembers it. It then says whether reading more is worthwhile, proposes links, and waits for approval.

## 2. Components

```mermaid
flowchart LR
  user([User]) --> claude[Claude]
  claude -->|skill| cli["lg command line (cli.py)"]
  hook["Approval hook (Claude Code only)"] -.->|asks the user| claude

  subgraph core["linkgraph package"]
    pipe[pipeline.py]
    fetch["fetchers: web, folder, repo, ingest"]
    net["net: guard, client, robots"]
    worker["worker.py: isolated extraction"]
    extract["extractors: html, markdown, json, pdf, text"]
    suggest["suggest: score, assess, judge, policy"]
    store[("store.py and SQLite")]
    safe["sanitize.py: note safety and redaction"]
    render["render: vault, graph_json, html"]
    bundle[bundle.py]
  end

  cli --> pipe
  cli --> suggest
  cli --> bundle
  pipe --> fetch
  pipe --> worker
  worker --> extract
  pipe --> store
  fetch --> net
  suggest --> store
  bundle --> store
  render --> store
  render --> safe
  cli --> safe
  net --> web[(Public web)]
  fetch --> disk[(Folders the user named)]
  fetch --> git[(git remote)]
  render --> views["Notes, graph.json, graph.html"]
```

| Module | Responsibility | Rule enforced by a test |
|---|---|---|
| `cli.py` | Parse commands, print one JSON object, map errors to exit codes | All text leaving the process passes through `sanitize` |
| `pipeline.py` | Crawl, fetch approved pages, refresh | Only the main thread writes to the store |
| `net/` | Address checks, pinned connections, redirects, limits, robots | The only code that imports `socket`, `ssl`, `http.client` or `urllib.request` |
| `fetchers/` | Turn a reference into bytes | Only `repo.py` starts `git`, with isolated configuration |
| `worker.py` | Run one extraction in a child process with a time limit | Extractors never run in the main process |
| `extractors/` | Turn bytes into a `Document` | No network, store or file writes |
| `suggest/` | Eligibility, score, verdict, judgement check | No network access |
| `store.py` | Schema, transactions, lock, queries | The only code containing SQL |
| `sanitize.py` | Neutralise active content; redact secret URL parameters | Every view and export uses it |
| `render/` | Rebuild views from the store | Writes only files it owns, inside the workspace |
| `bundle.py` | Export and import | Imported data grants no permission |

## 3. Trust boundaries

```mermaid
flowchart TB
  subgraph untrusted["Untrusted"]
    pages[Web pages, robots files, redirects]
    repo[Repository and folder contents]
    zip[Imported ZIP]
  end
  subgraph model["Partly trusted: may be deceived by what it reads"]
    claude["Claude: commands, ingest and judgement files"]
  end
  subgraph trusted["Trusted"]
    user([User])
    code[Installed plugin code]
  end
  subgraph local["Protected assets"]
    files[User files and credentials]
    lan[Private network]
    ws[Workspace]
  end

  pages -->|"B1: guarded client, limits"| code
  repo -->|"B2: confined reads, secret skipping"| code
  zip -->|"B3: path checks, data only"| code
  claude -->|"B4: schema checks, approval rule"| code
  code -->|"B5: sanitised views"| user
  code -->|"B6: short summaries, marked as data"| claude
  user -->|approves| claude
  code --- ws
  code -.->|never| lan
  code -.->|only named folders| files
```

B4 and B6 matter most: Claude reads untrusted text and also issues commands. The code cannot tell whether a command reflects the user's wish. See [threat-model.md](threat-model.md), threat T1.

## 4. Data flow

### 4.1 Reading new inputs

```mermaid
sequenceDiagram
  actor U as User
  participant C as Claude
  participant L as cli
  participant P as pipeline
  participant F as fetcher
  participant W as worker
  participant S as store
  participant R as render
  U->>C: Read these, I want to learn X
  C->>L: crawl refs --goal X
  L->>S: open workspace, take lock
  L->>P: crawl(inputs, goal)
  P->>S: find or create node, mark approved
  loop each approved node, at most one per host at a time
    P->>S: set fetching with lease
    P->>F: fetch(source, limits)
    F-->>P: Fetched
    P->>W: extract(Fetched)
    W-->>P: Document
    P->>S: save_page, one transaction
  end
  L->>R: render_all
  R->>S: read
  L-->>C: one JSON object: summary, failed, needs_help
```

Pages are fetched in parallel but **committed in queue order**, so identical input produces identical identifiers.

### 4.2 One page through the pipeline

```mermaid
flowchart TD
  ref[Input reference] --> id["identify: urls.normalize_url or path key"]
  id --> known{Already read?}
  known -->|yes| skip[Report as known, no request]
  known -->|no| pol{"policy.may_fetch"}
  pol -->|no| refuse[Refuse]
  pol -->|yes| rob{robots allows?}
  rob -->|no| blocked[blocked]
  rob -->|yes| get["client: check address, pin, request"]
  get --> red{Redirect?}
  red -->|"yes, max 5"| rob
  red -->|no| lim{Within size and time limits?}
  lim -->|no| fail[failed or skipped]
  lim -->|yes| ext["worker: extract"]
  ext --> login{Login page?}
  login -->|yes| nl[needs_login, content not saved]
  login -->|no| save["store.save_page: text, links, terms"]
  save --> merge["resolve redirect and canonical identity"]
```

### 4.3 Suggest, approve, fetch

```mermaid
sequenceDiagram
  actor U as User
  participant C as Claude
  participant H as Approval hook
  participant L as lg
  C->>L: suggest
  L-->>C: verdict, missing terms, ranked links
  C->>L: judge --file (ratings only)
  C->>U: These links look useful. Which ones?
  U->>C: 1 and 3
  C->>H: approve S12 S15
  H->>U: Permission prompt
  U->>H: Allow
  H->>L: approve S12 S15
  C->>L: fetch
  L->>L: read exactly the approved pages
```

`suggest` and `judge` make no network request. The hook step exists only in Claude Code.

### 4.4 Content leaving the workspace

```mermaid
flowchart LR
  db[("Store: raw URLs, all pages")] --> red["sanitize: redact secrets"]
  red --> priv{"Private, or learned from a private page?"}
  priv -->|"no, or user asked"| out["graph.json, graph.html, export"]
  priv -->|yes| drop["Left out and counted"]
  red --> notes["Local notes and JSON output"]
```

An export is **built as a new database** from allowed rows. Deleting rows from a copy would leave their text in free pages and search-index segments.

## 5. Reliability

| Concern | Design |
|---|---|
| Interrupted run | One transaction per page; 10-minute lease on `fetching`; expired leases return to `approved` |
| Two writers | Lock file; the second exits with code 4 |
| Repeat run | No page requests and no changed bytes |
| Partial or failed fetch | Never closes existing links |
| Network | Connect 10 s, read 30 s, total 60 s; 3 tries with backoff; 4 requests in total, 1 per host |
| Size | 10 MB text types, 50 MB and 2,000 pages PDF, 5 redirects, 5,000 JSON links; the same limits apply to `ingest` |
| Extraction | Child process with a wall-clock limit everywhere; CPU and memory limits where the operating system enforces them, to be verified per platform |
| Errors | Expected failures are `LinkGraphError(code, message, retryable)`; anything else exits 1 with a generic message, detail on stderr |
| Old Python | The launcher checks the version first and prints a JSON error below 3.11 |

## 6. Extension points

Each is a registry of `name -> "module:Class"`, imported only when used. Adding an entry means one new module and one `register` line; `pipeline.py` does not change.

| Interface | Methods | Version 1 |
|---|---|---|
| `Fetcher` | `handles(ref)`, `identify(ref)`, `fetch(source, limits)` | web, folder, repo, ingest |
| `Extractor` | `handles(mime, ref)`, `extract(fetched)` | html, markdown, json, pdf, text |
| `Renderer` | `render(store, out, options)` | vault, graph_json, html |
| `Policy` | `may_fetch(node)` | suggest only |

Registration happens only in shipped code. No configuration file or workspace can name a module to load.

## 7. Packaging and repository

```text
.claude-plugin/marketplace.json
plugins/crawl-and-graph/          built output, committed
  .claude-plugin/plugin.json
  hooks/hooks.json, approval_guard.py
  skills/crawl-and-graph/SKILL.md, references/, scripts/lg.py, scripts/lib/
src/linkgraph/                    source
packaging/                        skill and plugin sources, build_dist.py
tests/unit, integration, security, fixtures, eval
docs/
```

A test rebuilds the plugin folder and fails if it differs from the committed one, or if any bundled library does not match its pinned hash.

## 8. Key decisions

| # | Decision | Rationale | Main cost |
|---|---|---|---|
| 1 | Own small engine, not Crawl4AI | Installs inside a skill; one guarded network path; keeps every link | No JavaScript rendering |
| 2 | Command line inside a skill, packed as a plugin | Works across Claude surfaces | Each surface needs its own check |
| 3 | SQLite is the truth; files are views | Transactions, history, safe re-runs | Not readable by eye |
| 4 | Suggest and wait | Owner's choice; no automatic crawl loop | More turns |
| 5 | One offline HTML graph | Opens from disk, no server | Cannot trigger actions |
| 6 | No embeddings or API key | Scores are explainable; no downloads | Misses synonyms |
| 7 | Logins stay in the user's browser | The tool never handles credentials | One page at a time |
| 8 | Extract in a child process | A hostile document cannot hang or exhaust the main process | Process start cost per page |
| 9 | Imported data grants no permission | A ZIP is untrusted input | Approvals must be given again after import |
| 10 | Approval hook as a second layer | Puts a real prompt between a deceived model and a fetch | Claude Code only; see threat model |

Alternatives for decisions 1 to 7 are compared in [plan/ARCHITECTURE.md](plan/ARCHITECTURE.md).

## 9. Changes to the plan

### 9.1 Accepted in Stage 1

| ID | Change |
|---|---|
| D1 | Decode percent-escapes before filtering tracking parameters |
| D2 | Run `git` with system and global configuration disabled, no credential helper, no redirects, and the checked address pinned (`http.curloptResolve`) |
| D3 | Keep only known code-fence languages, so plugins cannot execute page content |
| D4 | Neutralise the `linkgraph` note markers everywhere, including inside code |
| D5 | Apply link and image rules to Markdown and ingested text too |
| D6 | Never hand robots, forbidden or policy blocks to another reader; ask before working around a network block |
| D7 | Raw URLs stay in the local database (directory 0700, file 0600); redact everywhere else |
| D8 | Also filter link targets, anchors and context learned from private pages |
| D9 | Refuse `::/96` addresses as well as the listed forms |
| D10 | Limit the size, time and nesting of ingest, extraction and PDF parsing |
| D11 | Refuse host names that change under IDNA mapping |
| D12 | Create the search table from code, only when FTS5 exists |

### 9.2 Found in Stage 2, awaiting approval

| ID | Problem in the plan | Proposed change |
|---|---|---|
| N1 | `schema.sql` stores no page text. It exists only in the optional search table and the notes, so notes cannot be rebuilt as the design states | Add `body_markdown` to `snapshots` |
| N2 | An imported database carries approvals, user origin, folder paths, note paths and configuration. A later `fetch` or `refresh` could read attacker-chosen paths | Import pages and links only. Reset approvals and origin, mark folder and repository sources inactive, regenerate note paths, ignore configuration and robots cache |
| N3 | A workspace is picked up from any parent folder, so a cloned repository could plant one | Remove parent discovery: `--workspace`, then `LINKGRAPH_HOME`, then `~/LinkGraph` |
| N4 | `CHECK` lists on `sources.kind` and `snapshots.via` force a migration for every new source | Validate against the registry in code |
| N5 | A redirect from `https` to `http` is followed | Refuse it |
| N6 | `graph.html` allows any inline script (`'unsafe-inline'`) | Allow only the hashes of the two shipped scripts, if the browser test passes with them |
| N7 | `export --out` can write anywhere, against the rule that writes stay in the workspace | Keep the option, never overwrite an existing file |
| N8 | The hook covers only `crawl` and `approve` | Also prompt for `import`, `--ignore-robots` and `--include-private` |

## 10. Verification approach

| Level | Covers |
|---|---|
| Unit | Each module; the contract vectors; new vectors for D1, D9, D11 |
| Integration | A local fixture server, folder and repository fixtures, the whole command line |
| Security | The hostile set and one test per threat in [threat-model.md](threat-model.md) |
| Browser | `graph.html` from disk, network off, no console errors, no injected code |
| Behaviour | Eight skill scenarios in Claude Code (T19), including the hook under each permission mode |
