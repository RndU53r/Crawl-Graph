# Does the score find useful links?

```bash
uv run python tests/eval/run_eval.py
```

Six real pages were read on 29 December 2026. For each, `cases/<name>.json` holds the goal, the
links with their labels and sections, word counts, and a hand-marked list of useful links. Page
text is not stored. The figure is the share of useful links among the first 5.

| Case | Page read | Eligible | Useful | Score | Page order | Random |
|---|---|---|---|---|---|---|
| docs | Python `urllib.request` reference | 44 | 8 | 0.20 | 0.40 | 0.18 |
| blog | Python blog front page | 16 | 3 | 0.60 | 0.00 | 0.19 |
| list | awesome-python list | 634 | 13 | 1.00 | 0.00 | 0.02 |
| repo | protego repository (5 files) | 19 | 3 | 0.40 | 0.00 | 0.16 |
| api | GitHub API description of CPython | 25 | 3 | 0.20 | 0.00 | 0.12 |
| mixed | Wikipedia, Web crawler | 488 | 14 | 0.60 | 0.00 | 0.03 |
| **mean** | | | | **0.50** | **0.07** | **0.12** |

The score beats both other orders on average. It loses to page order on the documentation page,
where links to the built-in types that the page merely mentions outrank the related modules.
The API case also stays low: its links carry only field names such as `contributors_url`, which
give the score little to work with.

## How much to trust this

- Six cases is small, and one person (the author of the code) marked the useful links. The marks
  were made before the scores were first run.
- The list case is easy: its useful links sit under headings that share words with the goal.
- The thresholds of the verdict (LLD 10.4) are not measured here; only the order of links is.

## Changes made from this evaluation

No weight was changed.

| Change | Why | API case before | After | Mean before | After |
|---|---|---|---|---|---|
| Exclude address templates such as `releases{/id}` | They cannot be fetched | 0.20 (51 eligible) | 0.20 (25) | 0.50 | 0.50 |

## Adding a case

Crawl into an empty folder, save it, then fill in `useful` before running the report:

```bash
uv run python tests/eval/run_eval.py --capture ../my-workspace my-case
```
