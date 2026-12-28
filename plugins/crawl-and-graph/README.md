# Crawl and Graph

Reads the links, files and folders you give it into Markdown notes and a link graph, then
suggests what to read next and waits for your answer.

```text
/plugin install crawl-and-graph --marketplace RndU53r/Crawl-Graph
```

Needs Python 3.11.5 or newer as `python3`, and git 2.37 or later to read repositories.

The plugin adds one skill and one approval hook. The hook asks before a command reads new
places (`crawl`, `approve`, `import`, `--ignore-robots`) or includes private pages
(`--include-private`). It is a second layer, not a guarantee.

Built from the `packaging` and `src` folders of the repository; do not edit by hand.
