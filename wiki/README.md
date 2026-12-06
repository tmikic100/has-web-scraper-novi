# Athletics DB wiki

Croatian athletics results from has.hr, loaded into a database every week,
served by a small API and shown on a static website: athlete careers, club
statistics (World Athletics points) and club records.

## Pages

| Page | What it covers |
|---|---|
| [Architecture](architecture.md) | How the pieces fit, what runs where, weekly jobs |
| [Data pipeline](data-pipeline.md) | has.hr files → parsed rows → database, and has.hr's quirks |
| [Database](database.md) | Tables, keys and the rules that keep rows unique |
| [API](api.md) | Every endpoint and what it reads |
| [Club records](club-records.md) | The rules a mark has to pass to be a club record |
| [Points and rankings](rankings.md) | WA points, national / European / world ranks |
| [Website](website.md) | The pages in `docs/` and their shared JS |
| [Operations](operations.md) | Running locally, deploying, checking against has.hr |
| [Glossary](glossary.md) | has.hr codes and Croatian terms used in the code |

## Repo map

```
app/        the API (what Railway runs)
pipeline/   the weekly update: download → parse → build → rank
tools/      scripts run by hand
data/       has.hr files, test fixtures, local databases
docs/       the website (GitHub Pages)
wiki/       this documentation
```

## Reading order for a code review

1. [Architecture](architecture.md), for the whole picture.
2. `pipeline/parse_tables.py`, starting from its module docstring, then
   `parse_standard_file`. Most of the has.hr-specific logic is here.
3. `pipeline/build_db.py`: `Loader.load_row` is how one result becomes rows.
4. `app/api.py`: the module docstring lists the sections;
   `_compute_records` is the most involved part.
5. `pipeline/wa_ranking.py`: only if rankings are in scope.

Every Python module starts with a docstring saying what it's for and how to
run it.
