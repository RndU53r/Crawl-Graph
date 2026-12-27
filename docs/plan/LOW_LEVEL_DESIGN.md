# Link graph: low-level design

This is the specification to build from. "Must" marks behaviour that a test checks. Files in [contracts/](contracts/) are binding: where prose and a contract file differ, the contract file wins.

| Contract file | Fixes |
|---|---|
| [schema.sql](contracts/schema.sql) | Database tables |
| [payloads.schema.json](contracts/payloads.schema.json) | `graph.json`, ingest file, judgement file |
| [reference.py](contracts/reference.py) | URL clean-up and link score |
| [url_vectors.json](contracts/url_vectors.json), [scoring_vectors.json](contracts/scoring_vectors.json) | Expected results for those two |
| [SKILL.md](contracts/SKILL.md) | Skill text |

## 1. Repository layout

Create the new repository at the root of this repository.

```text
link-graph/
  pyproject.toml            Python >=3.11, console script lg = linkgraph.cli:main
  LICENSE  NOTICE  README.md  AGENTS.md
  src/linkgraph/
    model.py                dataclasses and enums (section 2)
    registry.py  errors.py  config.py
    urls.py                 URL identity (section 3)
    store.py                all SQL lives here (section 4)
    schema.sql              copy of contracts/schema.sql
    net/guard.py            address checks and pinned connections (section 6)
    net/client.py           the only module that opens network connections
    net/robots.py
    fetchers/web.py  folder.py  repo.py  ingest.py      (section 7)
    extractors/html.py  markdown.py  text.py  json_.py  pdf.py   (section 8)
    terms.py                tokenizing and term counts
    pipeline.py             crawl, fetch, refresh (section 9)
    suggest/score.py  assess.py  judge.py  policy.py    (section 10)
    render/vault.py  graph_json.py  html.py             (sections 11, 12)
    render/assets/viewer.js  viewer.css  vis-network.min.js
    bundle.py               export and import
    cli.py                  (section 13)
    mcp_server.py           optional extra, milestone 7
  packaging/
    skill/SKILL.md  skill/references/fallbacks.md  skill/references/judging.md  skill/scripts/lg.py
    plugin/.claude-plugin/plugin.json
    build_dist.py
  tests/unit/  tests/integration/  tests/fixtures/site/  tests/fixtures/folder/  tests/eval/
```

**Runtime packages.** All are pure Python, so they can ship inside the skill. Versions were read from PyPI on 28 December 2026.

| Package | Pin | Licence | Used for |
|---|---|---|---|
| beautifulsoup4 | 4.15.* | MIT | HTML parsing with the built-in `html.parser` |
| soupsieve | newest release that accepts Python 3.11.0 | MIT | Needed by beautifulsoup4. Version 4.1.6 needs Python 3.11.5 |
| markdownify | 1.2.* | MIT | HTML to Markdown |
| typing-extensions | latest | PSF-2.0 | Needed by beautifulsoup4 |
| pypdf | 7.4.* | BSD-3-Clause | PDF text and link annotations |
| pathspec | 1.1.* | MPL-2.0 | `.gitignore` rules |
| protego | 0.7.* | BSD-3-Clause | robots.txt |

Networking uses the standard library. Do not add `lxml`, `requests`, `numpy` or `networkx` to the core.

**Graph library.** vis-network 9.1.9, file `dist/vis-network.min.js`, SHA-256 `f6ee3a6560dd2bc7fce0b08149a30f2111e78255c5bb677e02c6517acc770379`. The copy in the reviewed ai-knowledge-graph repository matches the published file. The build must check this hash.

## 2. Types and interfaces

```python
@dataclass(frozen=True)
class SourceRef:            # what to read
    node_id: str
    kind: str               # 'web' | 'folder' | 'repo'
    ref: str                # URL or absolute path
    etag: str | None = None
    last_modified: str | None = None

@dataclass(frozen=True)
class Fetched:              # raw result of a fetch
    ref: str
    final_ref: str
    redirects: tuple[str, ...]
    status: int | None
    mime: str               # sniffed type, lower case, no parameters
    charset: str | None
    body: bytes
    etag: str | None
    last_modified: str | None
    truncated: bool
    not_modified: bool
    via: str                # 'http' | 'file' | 'git' | 'ingest' | 'browser'

@dataclass(frozen=True)
class FoundLink:
    url: str                # absolute, not yet normalized
    anchor: str
    section: str
    context: str
    locator: str
    position: str           # 'body' | 'list' | 'nav' | 'aside' | 'footer' | 'data'
    nofollow: bool

@dataclass(frozen=True)
class Document:             # result of extraction
    title: str
    description: str
    markdown: str
    body_without_links: str # for term counts
    headings: tuple[str, ...]
    links: tuple[FoundLink, ...]
    links_complete: bool
    canonical: str | None
    warnings: tuple[str, ...]

class Fetcher(Protocol):
    name: str
    def handles(self, ref: str) -> bool: ...
    def fetch(self, source: SourceRef, limits: Limits) -> Fetched: ...

class Extractor(Protocol):
    name: str
    def handles(self, mime: str, ref: str) -> bool: ...
    def extract(self, fetched: Fetched) -> Document: ...

class Policy(Protocol):
    def may_fetch(self, node: Node) -> bool: ...

class Renderer(Protocol):
    name: str
    def render(self, store: Store, out: Path, options: RenderOptions) -> list[Path]: ...
```

`registry.py` has `register(kind, name, "module:Class")` and `create(kind, name)`. The import happens in `create`. An unknown name must raise an error that lists the known names. Extractors are tried in registration order, most specific first.

Expected failures raise `LinkGraphError(code, message, retryable)`, using the codes in section 5. Anything else is a bug and must not be caught silently.

## 3. URL identity

`normalize_url` in [reference.py](contracts/reference.py) produces the identity key. It:

- lower-cases scheme and host, converts international names, and drops the default port and a trailing dot on the host
- resolves `.` and `..`, and unifies percent-encoding
- removes `utm_*`, `gclid`, `fbclid`, `msclkid`, `mc_cid`, `mc_eid` and `igshid`
- sorts parameters by name and keeps the order of repeated names
- drops the fragment unless it starts with `/` or `!/`

It keeps `ref`, trailing slashes, `www` and the http/https difference, because removing them can merge different pages. Redirects merge those cases safely.

**Fetching uses the original URL** in `nodes.fetch_ref`, not the key.

| Thing | `node_key` |
|---|---|
| Web page | normalized URL |
| File in a folder or repository | `file:<source_id>/<relative path with forward slashes, NFC>` |
| Repository | `repo:<normalized clone URL without .git>` |

`node_id` is `n_` plus the first 16 hex digits of the key's SHA-256.

**Merging.** After a successful fetch, in this order:

1. *Redirect.* If the final URL has a different key, that key becomes the node's identity and the requested key becomes an alias.
2. *Canonical.* Accept `rel=canonical` only when it is on the same host, and is not the site root unless the page itself is the root.
3. *Existing node.* If the target key already belongs to another node, `store.merge_nodes(from_id, into_id)` moves links, aliases, snapshots and suggestions in one transaction. If moving a link would break the one-open-link rule, combine the two: add the counts, keep the earliest `first_seen_at` and the latest `last_seen_at`.
4. *Same content, different URL.* Do not merge. Add the warning `same_content_as:<node_id>`.

A node keeps its `node_id` and `note_path` after its key changes.

**Same-host tests** compare whole host labels: `a == b`, or one ends with `"." + other`. Plain suffix tests are forbidden, because they treat `notexample.com` as part of `example.com`.

## 4. Store

The schema is [schema.sql](contracts/schema.sql). It was loaded and its one-open-link rule checked in SQLite 3.54.

- **Location:** `<workspace>/.linkgraph/graph.db`. Obsidian ignores folders that start with a dot.
- **Open:** `foreign_keys=ON`, `journal_mode=DELETE`, `busy_timeout=5000`. Refuse a `schema_version` newer than the code. Run numbered migrations for older ones, after copying the database file.
- **Lock:** commands that write take `<workspace>/.linkgraph/lock`, created exclusively and holding the process id, host and time. On the same host, a lock whose process is gone may be taken over. On another host, it may be taken over after 10 minutes. Otherwise exit with code 4.
- **Transactions:** saving one page is one transaction: snapshot, links, terms, search text and status. A crash leaves either the old page or the new page.
- **Search:** use FTS5. If the Python build lacks it, skip that table and fall back to `LIKE`.

**Saving a page** (`store.save_page(node, fetched, document)`):

1. Compute `content_hash` over `document.markdown`.
2. If it equals the current snapshot's hash, move `last_checked_at` forward and set the status to `fetched`. Still compare links, because a menu can change while the text does not.
3. Otherwise insert a snapshot, and replace the page's terms and search text.
4. For each target in the new link list, group repeats into one row. Keep the anchor from the best position (`body`, `list`, `data`, `aside`, `nav`, `footer`). If an open link exists, update `last_seen_at` and `last_snapshot_id`. If not, insert one.
5. **Close missing links only if** the snapshot is `complete` and `links_complete` is true. Set `closed_at` and never delete the row.
6. A link that returns gets a new row.

`complete` is true when the response was 2xx, was not truncated, and was not recognized as a login page or an empty page. A failed fetch must never close links.

## 5. Statuses and reason codes

```mermaid
stateDiagram-v2
  [*] --> discovered: seen as a link
  [*] --> approved: given by the user
  discovered --> approved: user approves
  discovered --> dismissed: user declines
  discovered --> skipped: rule excludes it
  dismissed --> approved: user changes their mind
  approved --> fetching
  fetching --> fetched
  fetching --> failed
  fetching --> blocked
  fetching --> needs_login
  fetching --> skipped
  failed --> approved: retry
  needs_login --> fetched: ingest
  blocked --> fetched: ingest
  failed --> fetched: ingest
  fetched --> fetching: refresh
```

`fetching` carries a 10-minute lease. A command that starts and finds an expired lease must set the node back to `approved`.

| Status | Codes in `status_reason` |
|---|---|
| failed | `timeout`, `dns_error`, `tls_error`, `connection_error`, `http_4xx`, `http_5xx`, `rate_limited`, `too_many_redirects`, `parse_error`, `git_error`, `not_found` |
| blocked | `robots_blocked`, `robots_unreachable`, `private_address`, `forbidden`, `network_blocked` |
| needs_login | `http_401`, `login_redirect`, `login_form` |
| skipped | `too_large`, `unsupported_type`, `secret_file`, `secret_content`, `ignored_by_rule`, `outside_root`, `action_link`, `trap_pattern` |

**Recognizing a login page:** status 401; a redirect to a path with a segment `login`, `signin`, `sign-in`, `sso` or `auth`; or a 200 page with a password field and fewer than 150 words. Do not save such a page as content.

**Recognizing an empty page:** fewer than 30 words and at least one script. Save it, add the warning `needs_browser`, and list it under `needs_help`.

## 6. Safe fetching

Every request goes through `net/client.py`: pages, robots files and redirects. A test must fail if any other module imports `socket`, `http.client`, `urllib.request` or `ssl`.

**Address check** (`net/guard.py`), before each connection and again for each redirect:

1. Allow only `http` and `https`, no credentials in the URL, and ports 80, 443 and 1024 to 65535.
2. Resolve the host. Unwrap addresses that hide an IPv4 address: IPv4-mapped, NAT64 `64:ff9b::/96`, 6to4 `2002::/16` and Teredo `2001::/32`. Reject if **any** resolved address is not global or is multicast.
3. Connect to the address that was checked, while TLS verifies the original host name. This closes the gap where DNS changes between check and use.

I tried steps 2 and 3 with the standard library. A normal HTTPS page loaded, and `localhost`, `169.254.169.254`, `10.0.0.1`, `0x7f.1` and `::ffff:127.0.0.1` were refused. **`64:ff9b::7f00:1` was allowed by Python's own `is_global`**, so the unwrapping in step 2 is required.

```python
class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        address = checked_addresses(self.host, self.port)[0]      # raises private_address
        raw = socket.create_connection((address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
```

**Behind a proxy.** Cloud sandboxes may route traffic through one. If `HTTPS_PROXY` or `HTTP_PROXY` is set and `NO_PROXY` does not match, tunnel through it. Still reject private literal addresses and any name that resolves locally to a private address. Add the warning `proxy_used`, because the address cannot be pinned.

| Limit | Value |
|---|---|
| Connect, read, whole request | 10 s, 30 s, 60 s |
| Redirects | 5 |
| HTML, text, JSON, robots after decompression | 10 MB, 10 MB, 10 MB, 500 KB |
| PDF | 50 MB, 2,000 pages |
| Requests at once | 4 in total, 1 per host |
| Pause between requests to one host | 1 s, or `Crawl-delay` up to 30 s |
| Tries | 3, for timeouts, 429 and 5xx, waiting 2 s then 8 s. Obey `Retry-After` up to 120 s, otherwise fail as `rate_limited` |

Send `Accept-Encoding: gzip`, decompress in chunks and stop at the limit. Send `User-Agent: link-graph/<version> (user-directed reader)`. Never put the user's name, email or project in a request. Send no cookies.

**Robots rules** apply to every web fetch.

- Parse with protego using the product token `link-graph`. Cache for 24 hours in `hosts`.
- 4xx means allowed. 5xx or no answer means `robots_unreachable`, unless a cached copy exists.
- If the user insists on a page they typed themselves, `fetch --ignore-robots <id>` works for that page only and records the warning `robots_overridden`. Approved suggestions cannot use it.

**Check again before fetching:** when a node has an ETag or Last-Modified, `refresh` sends `If-None-Match` or `If-Modified-Since`. A 304 only moves `last_checked_at`.

## 7. Fetchers

**web.** Uses section 6. Decide the type from the `Content-Type` header, then check the first bytes (`%PDF-`, `<!doctype html`, `{`, `[`). If they disagree, trust the bytes and add the warning `type_mismatch`.

**folder.** The user names a root, and nothing outside it is read.

- Do not follow symlinks. Skip pipes, sockets and devices.
- Honour nested `.gitignore` files plus an optional `.linkgraphignore`.
- Always skip `.git`, `.obsidian`, `.linkgraph`, `node_modules`, virtual environments, build folders, lock files, and the workspace itself.
- Read `.md .mdx .txt .rst .html .htm .json .pdf`. Report other files by count and extension.
- Create a container node for the folder with a `contains` edge to each file.
- Above 500 files, stop before reading and return `needs_confirmation` with the five largest subfolders. `--max-files` raises the limit.

**repo.** A URL counts as a repository when it is `https://github.com/<owner>/<name>`, optionally with `/tree/<branch>`, or ends in `.git`. The same pattern works for gitlab.com and bitbucket.org.

- Check the address with section 6. Then run git without a shell: `git -c core.hooksPath=/dev/null -c protocol.file.allow=never clone --depth 1 --single-branch --no-tags [--branch B] -- <url> <cache dir>`, with `GIT_TERMINAL_PROMPT=0` and `GIT_LFS_SKIP_SMUDGE=1`.
- Reject branch names that start with `-`. Time limit 180 s. Size limit 500 MB, checked while cloning.
- No submodules. **Never run anything from the clone.**
- List files with `git ls-files -z`. Read the README and documentation files as in *folder*. Code files are only counted by language in the repository's note.
- Save the commit SHA in `sources.version_ref`. If it has not changed, there is nothing to do.
- Add an alias for each file's web address (`/blob/<branch>/<path>`), so links from other pages reach the same node.
- The clone lives in `<workspace>/.linkgraph/cache/` and may be deleted at any time.

**ingest.** Takes the `ingest` payload. It opens no network connection and accepts any `http` or `https` URL, including private hosts, because Claude has already read the page. Text and Markdown go through the matching extractor, and the `links` list is added. `access` defaults to `private`.

**Secrets.** For `folder` and `repo`, skip by name: `.env*` except `.env.example`, `*.pem`, `*.key`, `*.p12`, `*.pfx`, `id_rsa*`, `.netrc`, `.npmrc`, `.pypirc`, `.git-credentials`, and anything under `.ssh`, `.aws`, `.gnupg` or `.gcloud`. Then scan the text for private key headers, `AKIA[0-9A-Z]{16}`, `gh[pousr]_[A-Za-z0-9]{36,}`, `xox[abprs]-` and `sk-[A-Za-z0-9_-]{20,}`. A match skips the file as `secret_content` and reports its path but never the matched value.

## 8. Extractors

Every extractor must collect links from the whole document before it cuts anything away, and must report truncation in `warnings`.

**HTML**

1. Decode with the header's charset, then the meta tag, then UTF-8 with replacement.
2. Read `<title>`, the description, `rel=canonical`, and `<base href>`.
3. Collect every `a[href]`. Resolve against the base or the **final** URL. Ignore `#`, `javascript:`, `mailto:`, `tel:` and `data:`.
4. Take the position from the nearest ancestor: `nav`, `header` or `role=navigation` gives `nav`; `footer`; `aside`; inside `li` or `table` gives `list`; anything else is `body`.
5. `section` is the nearest heading before the link. `context` is the sentence around it.
6. Choose the main content: `article` or `main` if it holds at least 40% of the page's words. Otherwise use `body` without `nav`, `header`, `footer`, `aside`, `form`, `script`, `style` and `noscript`.
7. Convert to Markdown. Write images as `[image: alt](url)`, so opening a note does not contact other sites.

**Markdown.** Keep the text. Collect `[t](u)`, `<u>`, reference links and `[[wikilinks]]`, ignoring code blocks. Resolve relative links against the file's folder. A wikilink resolves to a unique file name in the same root; otherwise add the warning `unresolved_wikilink`.

**JSON.** Up to 200 KB, pretty-print it in a code block. Above that, write an outline: keys, types, array lengths, and the first three items of each array. Every string value that is an `http` or `https` URL becomes a link, with its path as the locator (`items[3].url`), the key as anchor and position `data`. Stop at 5,000 links with a warning. Newline-delimited JSON is handled line by line.

**PDF.** For each page write `<!-- page N -->` and its text. Links come from link annotations plus URLs printed in the text, with the locator `p. N`. If the average is under 20 words a page, add `needs_ocr`. A page that fails is skipped with a warning and the rest continue. Encrypted files fail as `parse_error`.

**Text.** Keep as it is and collect printed URLs.

**Note safety.** Outside code, escape `[[`, `%%` and `<` in extracted text, so a page cannot create false notes, hidden comments or HTML in the vault. Remove control characters and text-direction overrides from titles and anchors.

## 9. Pipeline

```text
crawl(inputs, goal):
  open or create the workspace; save the goal if given
  for each input: classify as web, folder or repo; create or find the node with origin=user
    if it is already fetched: add it to `already_known` and do not contact the site
    else set it to approved
  fetch_approved()
  render_all()
  return a summary with needs_help

fetch_approved(ids=None, limit=25):
  return expired leases to approved
  take up to `limit` approved nodes, or those named by id
  for each: check policy.may_fetch, set fetching, fetch, extract, save_page, resolve identity
  commit after each page, so an interruption loses at most the pages in progress
```

- Work runs in a pool of 4 threads. Only the main thread writes to the database.
- `policy.may_fetch` in version 1 is true only when `origin` is `user`, when the node has a suggestion with `decision='approved'`, or when its folder or repository was given by the user.
- New link targets get status `discovered` and depth = parent + 1. If a shorter route appears later, lower the depth.
- `refresh [ids] [--older-than 7d]` repeats pages that were fetched before, over HTTP or from disk. It must skip pages that came through `ingest` and list them under `needs_help`.
- Repeating `crawl` with the same inputs must make no page requests and change no files.

## 10. Should we read more?

### 10.1 Terms

`terms.tokenize`: normalize with NFKC, lower-case, match `[^\W_][\w+#.-]*`, strip trailing `.` and `-`, drop English stop words and tokens of one character, and drop a final `s` from words longer than three letters that do not end in `ss`. Short names such as `AI`, `Go` and `C#` survive.

`page_terms` counts words of the body with link text removed. Otherwise the wording of a link would count as knowledge of its topic.

### 10.2 Which links are eligible

Consider open links from fetched pages to nodes with status `discovered`. Exclude in this order and count each reason:

1. `unsupported_type`: images, video, audio, archives, styles, scripts and fonts, by extension.
2. `action_link`: a path segment or query name matching log out, sign out, delete, remove, unsubscribe, add to cart or share.
3. `trap_pattern`: more than 8 path segments, one segment repeated 3 times, more than 4 query parameters, or a dated path when over 20 such pages are already known on that host.
4. `private_address`: a literal private address or `localhost`.
5. `robots_blocked`: only if the host's robots file is already cached.

`suggest` must make **no network request**. If a host's robots file is unknown, add the reason "robots rules not checked yet". They are checked when the page is fetched.

### 10.3 Score

`score_link` in [reference.py](contracts/reference.py) combines five signals between 0 and 1, then subtracts penalties.

| Signal | Weight | Value |
|---|---|---|
| Relevance | 0.40 | Goal terms found in the link's anchor, section, context or URL path, divided by min(3, number of goal terms), at most 1 |
| Support | 0.20 | n / (n + 2), where n is the number of fetched pages that link to it outside menus and footers |
| New material | 0.15 | Average over the link's own terms of 1 / (1 + times the term occurs in fetched pages) |
| Position | 0.15 | body 1.0, list 0.8, data 0.6, aside 0.3, nav 0.2, footer 0.1 |
| Closeness | 0.10 | same folder of the site 1.0, same host 0.7, related host 0.5, other 0.3 |

- Minus 0.30 if the link appears on at least 60% of a host's fetched pages and that host has at least 5.
- Minus 0.10 if the anchor is empty or generic ("here", "click here", "read more", "link", "more").
- **Without a goal**, relevance uses the 12 strongest terms of the pages the user gave, counting title and heading words three times.

| Example | Score |
|---|---|
| Strong link in the same documentation section | 0.89 |
| On-topic link to another site | 0.64 |
| Link shared by four pages | 0.60 |
| Off-topic link in the text | 0.38 |
| "Click here" with no topic | 0.19 |
| Menu link on every page | 0.08 |

Order by score, then lower depth, then key, so the order never changes between runs. While other hosts have eligible links, show at most 8 per host among 20.

### 10.4 Verdict

- **Substantive page:** complete, with at least 150 words.
- **Coverage:** the share of goal terms that appear in a title or heading, or at least 3 times, on some substantive page.
- **Gain:** the average share of never-seen terms on the last 3 substantive pages at the time each was first read.

Take the first rule that matches:

| # | Condition | Verdict | Reason code |
|---|---|---|---|
| 1 | No eligible link | enough | `no_links_left` |
| 2 | Best score below 0.40 | enough | `only_weak_links` |
| 3 | Goal set, coverage ≥ 0.80, at least 5 substantive pages, gain < 0.15 | enough | `goal_covered` |
| 4 | No goal, at least 8 substantive pages, gain < 0.15 | enough | `little_new` |
| 5 | Goal set and some terms are uncovered | suggest | `goal_gaps` |
| 6 | Otherwise | suggest | `new_material` |

One page can never satisfy rules 3 or 4, and thin pages do not count. These are the two ways Crawl4AI's default rule stops too early.

The result always includes the top links, even for `enough`, so the user can overrule it. The thresholds are starting guesses. Task T17 measures them.

### 10.5 Reasons shown to the user

Reasons come from fixed templates, never from free text, at most three per link:

- `Mentions "rate limits", which your notes do not cover yet`
- `Linked from 4 pages you have read`
- `Same section of docs.example.com`
- `New site: example.org`
- `PDF` or `Code repository`
- `Robots rules not checked yet`

### 10.6 Claude's judgement

`suggest` returns `assessment_id`, coverage, missing terms, the candidates, and up to five notes worth reading before judging. Claude writes a `judgement` file, and `judge` checks it:

- It must match the schema, name an existing assessment, and rate only suggestions from that assessment.
- `suggest_more` needs at least one missing topic and one rating of 3 or more.
- If it is invalid, return the exact problem. The skill tells Claude to correct it once and otherwise to show the plain ranking.
- Ratings reorder the list: rating first, then score. A judgement can turn `suggest` into `enough`. It can turn `enough` into `suggest` only by naming what is missing.
- A judgement never approves or fetches anything.

## 11. Notes

```text
<workspace>/
  Start here.md            goal, verdict, counts, links to the graph and recent notes
  Suggestions.md           current suggestions with reasons, as ordinary web links
  pages/<host>/<slug>--<8 hex>.md
  files/<source name>/<slug>--<8 hex>.md
  graph.html  graph.json
  .linkgraph/              database, lock, cache, config
```

`slug` is the title in ASCII lower case with hyphens, at most 60 characters, or `page` if empty. The 8 hex digits come from `node_id`; use 12 if taken. A note's path is chosen once and kept even if the title changes.

```markdown
---
title: "Rate limits"
url: "https://docs.example.com/limits"
status: fetched
kind: page
access: public
fetched_at: "2026-12-28T10:00:00Z"
words: 812
warnings: []
tags: ["linkgraph/fetched"]
---
<!-- linkgraph:start -->
# Rate limits

(page text)

## Links to pages you have read
- [[pages/docs.example.com/quickstart--1a2b3c4d|Quickstart]] in "Next steps"

## Linked from
- [[pages/docs.example.com/index--9f8e7d6c|Documentation home]]

## Other links
- [Pricing](https://example.com/pricing)
<!-- linkgraph:end -->

(anything written below this line is the user's and is never changed)
```

- Only pages already read become wikilinks, so Obsidian's graph shows exactly what has been parsed. `graph.html` also shows what has not.
- Write every front matter value with `json.dumps`, which is valid YAML.
- When a page is read for the first time, re-render the notes that link to it.
- Before writing, compare the current generated block with `owned_files.written_hash`. If the user changed it, or the file is not ours, leave it alone and report `note_conflict`.
- Write to a temporary file in the same folder, then `os.replace`. Do not rewrite an unchanged file.
- Do not touch `.obsidian/`.

## 12. Graph file and browser view

`graph.json` follows the `graph` schema. Sort nodes by id and edges by source, target and kind. `group` is the host, folder name or repository name. Private nodes are left out and counted in `hidden_private` unless `--include-private` is given. Remove query parameters named like `token`, `key`, `sig`, `signature`, `secret`, `code`, `session`, or starting with `X-Amz-`, from every URL written to notes, `graph.json`, `graph.html` or an export.

`graph.html` is one file with the library, styles and data inside.

**Safety**

- Put data in `<script type="application/json" id="graph-data">`, with every `<` written as `\u003c`. Read it with `JSON.parse(element.textContent)`.
- Use `textContent` and `createElement` only. A test must fail if `viewer.js` contains `innerHTML`, `insertAdjacentHTML`, `document.write` or `</script`.
- Give node tooltips to vis-network as plain strings, never as elements.
- Open only `http:` and `https:` links, with `rel="noopener noreferrer"`.
- Include this policy, which was tested with vis-network 9.1.9:
  `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'; base-uri 'none'; form-action 'none'`

**Behaviour**

| Feature | Detail |
|---|---|
| Colour | By status: read, suggested, not read, failed or blocked, needs login. Also use shape, so colour is not the only cue |
| Size | By number of incoming links |
| Lines | `contains` dashed; closed links hidden until "Show removed links" is on |
| Default view | Read pages, plus current suggestions. "Show all found links" adds the rest |
| Large graphs | Above 400 visible nodes, start with one circle per site and open a site by clicking. Never lay out more than 400 at once |
| Layout | Stop movement after layout. Respect reduced-motion settings |
| Side panel | Title, site, status, reason, links in and out, Open page, Open note |
| Search and filters | Title or URL; site; status |
| List view | The same data as a sortable table, usable with a keyboard and screen reader |
| Suggestions | Tick links, then "Copy request" copies `Approve link-graph suggestions S12, S15` |
| Theme | Follows the system's light or dark setting |

Target: a 400-node view is usable within 3 seconds on a current laptop. The test layout took 1.4 seconds for 300 nodes and 900 links.

## 13. Command line

Every command prints one JSON object to stdout. Logs go to stderr.

```json
{"ok": true, "command": "crawl", "workspace": "/path", "summary": "Read 4 pages, 1 already known, 1 needs help.",
 "data": {}, "warnings": [], "failed": [{"id": "n_…", "url": "…", "code": "timeout"}],
 "needs_help": [{"id": "n_…", "url": "…", "code": "login_redirect", "help": "login"}],
 "next": ["suggest"]}
```

| Command | Purpose |
|---|---|
| `crawl <ref>... [--goal T] [--max-files N]` | Read the given inputs and rebuild the views |
| `ingest --file F` | Save content Claude read another way |
| `suggest [--limit 20]` | Verdict and ranked links |
| `judge --file F` | Check and store Claude's judgement |
| `approve S12 S15` / `dismiss S13` | Record the user's choice |
| `fetch [ids] [--limit 25] [--ignore-robots ID]` | Read approved pages |
| `refresh [ids] [--older-than 7d]` | Look for changes in pages already read |
| `status`, `show <ref>`, `search "<words>"` | Look things up |
| `goal "<text>"` | Set or change the goal |
| `graph [--include-private]` | Rebuild notes, `graph.json` and `graph.html` |
| `export [--out F] [--include-private]` / `import F` | Move a workspace as a ZIP |
| `forget <ref>` | Remove one page and its owned note, after `--yes` |
| `doctor` | Check Python, packages, network, git, FTS5 and write access |

- **Exit codes:** 0 done; 1 unexpected error; 2 wrong usage; 3 finished, but some items failed; 4 workspace is locked.
- **Workspace:** `--workspace`, then `LINKGRAPH_HOME`, then the nearest parent that contains `.linkgraph`, then `~/LinkGraph`. One default folder lets Claude Code and Cowork share memory.
- **Short output:** lists stop at 20 items with a `more` count, and page text is never printed. `--detail full` lifts the limit.
- **`approve`** accepts only pending suggestions, by number. There is no "approve everything" flag.
- **`import`** must refuse entries with absolute paths, `..` or links, more than 20,000 files, or more than 1 GB unpacked. It merges into an existing workspace by `node_key`, and the newer snapshot wins.
- **`export`** writes a filtered copy of the database, so private pages do not travel inside it.
- **Config:** `<workspace>/.linkgraph/config.json` may override weights, thresholds and limits. Unknown keys are an error.

## 14. Skill and plugin

`packaging/skill/scripts/lg.py` adds `scripts/lib/` to `sys.path` and calls `linkgraph.cli.main()`. `build_dist.py` fills `scripts/lib/` with the package and the unpacked wheels from section 1. No install step and no network are needed on first use.

`build_dist.py` writes:

- `dist/link-graph.skill`: a ZIP whose top folder is `link-graph/`.
- `dist/link-graph-plugin.zip`: `.claude-plugin/plugin.json`, `skills/link-graph/…`, `README.md`, `LICENSE`, `NOTICE`.
- `dist/THIRD_PARTY.txt`: name, version and licence of everything included.

It must fail if a wheel is not pure Python, if the graph library's hash differs, if SKILL.md uses a field outside the six standard ones, or if the plugin has a top-level `bin/`.

```json
{"name": "link-graph", "displayName": "Link graph", "version": "0.1.0",
 "description": "Read links and files, map how they connect, and decide what to read next.",
 "license": "Apache-2.0", "keywords": ["crawler", "knowledge-graph", "obsidian", "markdown"]}
```

**`references/fallbacks.md`** must cover these cases:

| `help` value | What Claude does |
|---|---|
| `login` | Ask the user to confirm the site and that they are signed in. Read the page with Claude in Chrome. Collect the text, and the links separately, because page text leaves out link addresses. Write the payload with `via: browser` and `access: private`, then run `ingest` |
| `network` | Read the page with the web fetch tool and `ingest` it with `links_complete: false`. Tell the user that adding the site to the allowed list avoids this |
| `browser` | Same as `login`, without asking about sign-in |
| `upload` | Ask the user to upload the file or a ZIP |

The file must say not to name exact browser tools, since names differ by surface, and never to work around a CAPTCHA, a paywall or a site's refusal.

**`references/judging.md`** holds the judgement format, the rating scale (0 unrelated, 3 probably fills a named gap, 5 clearly answers a missing part), and one worked example.

## 15. Security rules

1. All network access goes through the guarded client.
2. Fetch only what the user gave or approved.
3. Page content never becomes a command, a file path, SQL or HTML without escaping. All SQL uses parameters. Git runs without a shell.
4. Everything written stays inside the workspace. Check resolved paths before writing.
5. Never store credentials. The ingest format rejects unknown fields, so a cookie field cannot be added by accident.
6. Private pages stay out of exports and shared graphs unless the user asks.
7. No telemetry.
8. Repository content is only read, never run.

## 16. Tests

- **Unit:** every section above, with the contract vectors.
- **Fixture site:** a local server started by the tests, with redirects, a login page, robots rules, a slow page, 429 with `Retry-After`, a compressed oversized page, a JavaScript shell, a PDF and JSON. The guard refuses local addresses, so tests pass in a resolver object. No environment variable or command-line flag may switch the guard off.
- **Hostile set:** titles and anchors with `</script>`, `<!--<script>`, `[[`, `../`, quotes, direction overrides and 10,000 characters; a page that tells Claude to approve links; ZIP files with escaping paths.
- **Repeat test:** crawling twice makes no page requests and changes no bytes.
- **Crash test:** stop the process after each commit point, rerun, and compare with an uninterrupted run.
- **Browser test:** open `graph.html` from disk in Chromium with the network off, and check that there are no console errors and no injected code.
- **Evaluation set:** see task T17.

Unit tests must finish in under a minute and need no internet.

## 17. Later layers

**MCP server** (milestone 7). `mcp_server.py` calls the same functions as the command line. Use `mcp>=2.4,<3` and `from mcp.server import MCPServer`; the older `FastMCP` import is gone in version 2. Tools: `crawl`, `ingest`, `suggest`, `judge`, `approve`, `fetch`, `search`, `show`, `status`. Return summaries and file paths, not page bodies.

**Meaning layer** (after version 1). Claude writes claims of the form subject, relation, object, each citing a passage in a note. A script rejects claims whose passage does not exist. Exact names are merged, and near matches are only suggested. This is stored in separate tables and drawn as a separate layer, so the link graph never depends on it.

**Browser fetcher** (after version 1). An optional adapter for Crawl4AI 0.9.7 or newer, for JavaScript pages. It needs its own request filter, because a browser bypasses section 6. Include Crawl4AI's attribution notice in the README and in `lg --help`.
