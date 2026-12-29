# Threat model

Status: Stage 2 design, 28 December 2026. Controls are **planned**, not yet implemented or tested. Trust boundaries B1 to B6 are drawn in [architecture.md](architecture.md), section 3.

## 1. Assets

| Asset | Harm if lost |
|---|---|
| The user's approval of what gets read | Unwanted requests, data sent out, runaway cost |
| Local files and credentials (SSH keys, git credentials, `.env`) | Disclosure to the model, the notes or a third party |
| Private network and cloud metadata service | Access to internal systems |
| Private page content in the workspace | Disclosure through a shared export or graph |
| The user's notes | Corruption or loss |
| The user's browser and Obsidian | Code execution or tracking when a view is opened |

## 2. Attackers

A web page or repository author; a site the user visits that redirects elsewhere; someone who sends the user a workspace ZIP or a repository containing one; and a compromised dependency. An attacker who already controls the user's account is out of scope.

## 3. Threats and controls

ASVS numbers refer to requirements in OWASP ASVS 5.0.0 that the control addresses. "Residual" is what remains after the control.

| ID | Threat (boundary) | Controls | Residual | ASVS |
|---|---|---|---|---|
| T1 | Page text instructs Claude to approve or crawl (B6, B4) | Skill rules; `approve` takes only pending numbers; page text never appears in `summary` or `next`; approval hook | **High outside Claude Code.** See section 4 | 2.3.1 |
| T2 | Data sent out in a crawled URL chosen by a deceived model (B4) | Approval hook on `crawl`; URL shown in the prompt | As T1 | 14.2.3 |
| T3 | Request reaches a private address, directly, by redirect or by DNS change (B1) | Scheme and port allow-list; every resolved address checked; hidden IPv4 forms unwrapped; connection pinned; each hop rechecked | Any public host is allowed by design, so no domain allow-list. Behind a proxy the address cannot be pinned | 1.3.6, 15.3.2 |
| T4 | `git` bypasses the network guard or uses the user's credentials (B1) | D2: isolated configuration, no credential helper, no redirects, pinned address, no hooks, no submodules, no LFS | Flaws in `git` itself | 1.2.5 |
| T5 | Interception or downgrade (B1) | System certificate checks, TLS 1.2 or later, no `https` to `http` redirect (N5) | Plain `http` inputs are allowed with a warning, a deviation from 12.3.1 | 12.1.1, 12.3.2 |
| T6 | Huge or hostile document exhausts time, memory or disk (B1, B2) | Byte caps after decompression; child process with limits; page, link, file and clone caps | Memory limits differ by operating system | 5.2.1, 15.2.2 |
| T7 | Folder or repository read escapes its root or collects secrets (B2) | No symlinks, devices or sockets; resolved path checked; `/` and home refused; secret files skipped by name and content, values never printed | Secret patterns are not exhaustive | 5.3.2 |
| T8 | Command, SQL or code injection from content (B1, B2) | No shell; `--` before git arguments; parameterised SQL; no `eval`, `pickle` or module names from data | | 1.2.4, 1.2.5, 1.3.2, 1.5.2 |
| T9 | Script runs in `graph.html` (B5) | Escaped JSON data block; `textContent` only; restrictive policy; `http` and `https` links only | Flaws in vis-network | 3.2.2, 3.4.3 |
| T10 | A note runs code, loads remote content or forges structure in Obsidian (B5) | Escaping; D3 fence languages; D4 markers; D5 link and image rules; control and direction characters removed | Community plugins with other triggers | 3.2.2 |
| T11 | Malicious ZIP writes outside the workspace or exhausts disk (B3) | Refuse absolute paths, `..`, links; 20,000 files and 1 GB caps checked before and during unpacking | | 5.2.3, 5.2.5, 5.3.3 |
| T12 | Imported or planted workspace grants approvals or points at local files (B3) | N2 and N3; database opened read-only with untrusted schema disabled; expected tables only | Depends on approving N2 and N3 | 2.2.1 |
| T13 | Secret or private data leaks by export, output or log (B5, B6) | D7 redaction; D8 private filtering; export built fresh; no page text in output; no telemetry, cookies or personal data in requests | The local database and notes are **not encrypted**. Unusual parameter names are not recognised | 14.2.4, 16.2.5 |
| T14 | The tool overwrites or deletes the user's files (B5) | Ownership records and hashes; atomic writes; `forget` needs `--yes` and removes only owned files; paths checked after resolving | | 5.3.2 |
| T15 | Compromised or vulnerable dependency (build) | Exact versions and hashes; pure-Python wheels; bill of materials; rebuild comparison; `pip-audit` | A malicious release pinned before detection | 15.1.2, 15.2.4 |
| T16 | Corrupt state after crash or parallel run | Transactions, lock, leases | Lock takeover across hosts relies on time | 2.3.3, 16.5.3 |
| T17 | Errors reveal internals or fail open | Coded errors; last-resort handler; refusal is the default | | 16.5.1, 16.5.4 |

## 4. The approval hook and its limits

The code rule "fetch only what the user gave or approved" stops automatic link following. It does **not** stop a deceived model from running `crawl` or `approve`, because the command looks the same as a legitimate one.

In Claude Code a `PreToolUse` hook on `Bash` inspects each command and, for gated `lg` commands, returns `permissionDecision: "ask"`. It prompts whenever a command mentions the launcher and a gated word, preferring extra prompts to missed ones. If its own logic fails on such a command, it exits 2, which blocks.

| Limit | Detail |
|---|---|
| Other surfaces | Chat, Cowork and Projects are not covered; chat ignores hooks |
| Evasion | A command can be written so the text match misses it |
| Fail-open cases | A hook that times out, or cannot start, does not block. If `python3` cannot start, the command line cannot run that way either |
| Permission modes | Documentation says `ask` still prompts in auto mode. T19 saw the command refused in `default`, `acceptEdits`, `auto` and `dontAsk` with nobody to answer. `plan` ran no command, and `bypassPermissions` is **not tested** (see `tests/eval/skill_scenarios.md`) |
| Fatigue | A user can allow a prompt without reading it |

`onFailure: "block"` is not used: with a broken hook it would block every shell command.

## 5. Residual risks to accept

1. A deceived model can request a URL or approve a suggestion on surfaces without the hook (T1, T2).
2. Workspace content is stored unencrypted; anyone with the user's file access can read it.
3. Behind a proxy, private names that resolve only at the proxy cannot be blocked with certainty.
4. Secret detection and URL redaction use patterns and will miss some formats.

## 6. ASVS 5.0.0 applicability

This is a local command-line tool, not a web application, so the assessment is selective. It is not a claim of conformance to any ASVS level.

| Chapter | Applies | Note |
|---|---|---|
| V1 Encoding and Sanitization | Yes | T8 to T10 |
| V2 Validation and Business Logic | Yes | Schemas for ingest and judgement; approval sequence; limits |
| V3 Web Frontend Security | Partly | `graph.html` only; no server or response headers |
| V5 File Handling | Yes | T6, T7, T11, T14 |
| V12 Secure Communication | Partly | Outbound client only; see T5 |
| V13 Configuration | Partly | 13.2.4 allow-listing of destinations cannot apply to a general reader |
| V14 Data Protection | Yes | T13; no encryption at rest |
| V15 Secure Coding and Architecture | Yes | Section 7 |
| V16 Logging and Error Handling | Partly | No security audit log; a single-user tool |
| V4, V6 to V11, V17 | No | No service, authentication, sessions, tokens, own cryptography or WebRTC |

## 7. Components needing care

| Item | Why | Handling |
|---|---|---|
| `pypdf`, `beautifulsoup4`, `protego` | Parse hostile input | Run parsers in the child process where possible; fuzz-style tests |
| `vis-network` 9.1.9 | Runs in the user's browser with page-derived data | Hash checked at build; strings only |
| `git` subprocess | External program on remote input | D2 |
| ZIP handling | Writes files from untrusted archives | T11 tests |
| Slow operations | Cloning, PDF extraction, large graph layout | Time limits; graph grouped by site above 400 nodes |

**Proposed remediation times** for vulnerable dependencies, to be confirmed by the owner (ASVS 15.1.1): critical 7 days, high 30 days, others at the next release.

## 8. Security tests

Each threat T1 to T17 gets at least one test named after it in `tests/security/`, except T1 and T2, where the automated test covers the code rule and hook logic and the behaviour check in T19 covers the model.
