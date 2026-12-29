# Crawl and Graph

Reads links, files and folders into Markdown notes and a link graph. Under construction: the command line and the Claude Code plugin are built; the plugin has not yet been tried inside Claude.

Design: [docs/architecture.md](docs/architecture.md). Risks: [docs/threat-model.md](docs/threat-model.md).

## Install as a plugin

```text
/plugin marketplace add <path to this folder>
```

```text
/plugin install crawl-and-graph@crawl-and-graph
```

After changing `src` or `packaging`, rebuild with `uv run python packaging/build_dist.py`.

## Try it

Needs [uv](https://docs.astral.sh/uv/) and git 2.37 or later. Run from this folder.

```bash
uv run lg crawl https://docs.python.org/3/library/urllib.parse.html --goal "parsing URLs" --workspace ../demo
```

Open `../demo/graph.html` in a browser, or open `../demo` as an Obsidian vault.

| Command | Does |
|---|---|
| `crawl <link, file, folder or repository> ...` | Reads only what you name |
| `suggest` | Says whether to read more and ranks the unread links |
| `approve S12`, `dismiss S13` | Records your answer; reads nothing |
| `fetch` | Reads the approved pages |
| `status`, `search "<words>"`, `show <link>` | Looks things up |
| `refresh` | Checks read pages for changes |
| `export --out F`, `import F` | Moves a workspace |
| `forget <link> --yes` | Removes one page |

Every command prints one JSON object. Without `--workspace` it uses `~/LinkGraph`.

## Known limitation: certificate errors

The Python that uv downloads can reject some valid sites with `tls_error`. Point it at a current certificate file, for example with Homebrew:

```bash
SSL_CERT_FILE="$(brew --prefix)/etc/openssl@3/cert.pem" uv run lg crawl https://example.com --workspace ../demo
```
