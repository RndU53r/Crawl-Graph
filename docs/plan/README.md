# Link graph plan: start here

A plan for your own tool that reads links, PDFs, JSON, code repositories and local folders, saves them as Markdown, shows how they connect in a browser, and suggests what to read next. Nothing has been built yet.

| File | Use it for |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | What it does, how the parts fit, the decisions and why |
| [LOW_LEVEL_DESIGN.md](LOW_LEVEL_DESIGN.md) | Exact behaviour, for whoever writes the code |
| [BUILD_PLAN.md](BUILD_PLAN.md) | 21 tasks with files, order and checks |
| [tasks.json](tasks.json) | The same tasks for other tools |
| [contracts/](contracts/) | Database schema, file formats, reference code, test vectors and the skill text |
| Research notes (not in this repository) | Evidence from the nine repositories and Anthropic's documentation |

## Hand it to a build agent

Open the agent in the folder that holds `plan/` and paste this, changing the task number:

```text
Read plan/README.md, then build task T01 from plan/tasks.json.
Follow the sections it lists in plan/LOW_LEVEL_DESIGN.md and the files in plan/contracts/.
Work in link-graph/. Obey the "Rules for building" in plan/BUILD_PLAN.md.
Write the acceptance checks as tests first. When they pass, commit and stop.
Report what you built, the test output, and anything in the plan that was unclear.
```

## Choices made for you

Each is easy to change before the task shown.

| Choice | Set to | Change before |
|---|---|---|
| Name | `link-graph`. `linkgraph` and `link-graph` were unused on PyPI on 28 December 2026 | T01 |
| Licence of your repository | Apache-2.0 | T01 |
| Default folder for notes | `~/LinkGraph`, shared by Claude Code and Cowork | T13 |
| Robots rules | Obeyed. You can override them for one page you typed yourself | T05 |
| Pages behind a login | Read through your signed-in Chrome, never with a stored password | T08 |
| Link scores and stopping limits | Starting guesses, to be measured in T17 | T14 |

## What was checked and what was not

**Tried on this Mac:**

- The database schema loads, and its one-open-link rule works.
- The URL and scoring examples match the reference code.
- The safe-fetch method loads a normal page and refuses private addresses. It also showed one address form that Python alone lets through, which the design now covers.
- The offline graph page works from disk in Chrome with a hostile title. Large graphs were slow, so the design groups them by site.

**Not tried:** the tool itself, installing on any Claude surface, reading a signed-in page, opening the notes in Obsidian, and Safari or Firefox. Task T20 covers the Claude surfaces.

## Repositories reviewed

They are in local shallow copies that are not part of this repository. They were read, not run, except that the graph library file inside ai-knowledge-graph was used in the browser test after its hash matched the published release.

| Repository | Commit |
|---|---|
| [ai-knowledge-graph](https://github.com/robert-mcdermott/ai-knowledge-graph) | `8b33bb53bcd2` |
| [code-review-graph](https://github.com/RndU53r/code-review-graph) | `8116fdc69b50` |
| [crawl4ai](https://github.com/unclecode/crawl4ai) | `ae5bf8403c68` |
| [graphify](https://github.com/Graphify-Labs/graphify) | `7944ad69ac82` |
| [graphiti](https://github.com/getzep/graphiti) | `6a2a9daa06ea` |
| [graphrag](https://github.com/microsoft/graphrag) | `9f837908c0ca` |
| [knowledge-graph-of-thoughts](https://github.com/spcl/knowledge-graph-of-thoughts) | `57863c8406f6` |
| [knowledge_graph](https://github.com/rahulnyk/knowledge_graph) | `3447d58fcabc` |
| [markdown-crawler](https://github.com/paulpierre/markdown-crawler) | `63efddfa03df` |

> Copy of the original plan. Local file paths and personal initials were replaced. Where [the architecture](../architecture.md) records a change, it overrides this copy.
