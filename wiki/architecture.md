# Architecture

```
has.hr ──► pipeline/downloader.py ──► data/tablice_sezone/   raw season tables (HTML/text)
                                            │
                                pipeline/parse_tables.py     lines → ParsedRow
                                            │
                                pipeline/build_db.py         ParsedRow → database rows + WA points
                                            │
                                pipeline/wa_ranking.py       national / Europe / world ranks
                                            │
                          Postgres (Railway)  or  data/athletics.db (local)
                                            │
                                     app/api.py (FastAPI)
                                            │
                                     docs/ (static website)
```

## What runs where

| Piece | Where | Triggered by |
|---|---|---|
| Website (`docs/`) | GitHub Pages | every push to `master` |
| API (`app/`) | Railway, from the `Dockerfile` | every push to `master` |
| Database | Railway Postgres | — |
| Weekly update | Railway cron service `weekly-update` (`Dockerfile.pipeline`); `update-db.yml` for manual runs | Mondays 05:00 UTC |
| International ranks, on demand | GitHub Actions `update-international-ranking.yml` | manual only |

The update is one command, `python -m pipeline.weekly_update`, with three
modes: the current year (the weekly run), `--year YYYY` (one specific
season, e.g. last year in January) and `--initial` (an empty database, every
season). The first two do as little as possible:

1. Ask has.hr for each of the season's tables with `If-Modified-Since` the
   `Last-Modified` date the last successful run stored in `build_info`
   (`source_files_<year>`). An unchanged table answers 304 with no content.
   A table that comes back is compared by sha256.
2. Nothing changed: stop. Nothing is written, and the club directory isn't
   downloaded. (Only newly learned `Last-Modified` dates are saved.)
3. Something changed: download each changed table's other-gender twin (an
   age group's ranks are rewritten from both tables together) and the club
   directory, then `build_db --year Y --files <tables>` (new results plus the
   national ranks: each result's number in has.hr's lists; only values that
   differ are written) → rank history. The fingerprint is stored only after
   every step succeeds, so a failed run is redone the next time.
   International ranks (about 3 h of worldathletics.org requests) are
   switched off for now; see rankings.md.

The API image (`Dockerfile`) contains only `app/`. The weekly-update image
(`Dockerfile.pipeline`) adds `pipeline/` and the WA scoring tables.

## One database layer, two backends

`app/db.py` picks the backend from `DATABASE_URL`:

- **set** (Railway, GitHub Actions): Postgres. Schemas are real Postgres
  schemas (`public`, `test_build`).
- **unset** (local): SQLite files in `data/` (`athletics.db`,
  `athletics_test_build.db`).

All SQL is written once in sqlite3 style (`?` placeholders). The Postgres
wrapper translates `?` and batches inserts, and the SQLite wrapper translates
the few Postgres-only DDL bits.

GitHub Actions reaches Postgres through Railway's public proxy URL (repo
secret `DATABASE_URL`). The API uses the private internal URL.

## Incremental by design

has.hr's season tables only show each athlete's **current** season best. When
an athlete improves, the old mark disappears from has.hr. The build keeps
everything it has seen and only adds new results, which is how the season's
progression (and rank history) survives. `--fresh` rebuilds from scratch and
loses that history for the current season. It's only needed after schema or
discipline-name changes.

## has.hr is the reference

has.hr's national record lists are always right. When our club records differ
from them, the bug is on our side (parsing, mapping or missing data). Those
lists are **not** loaded into the database. `tools/check_records.py` compares
against them on demand (see [Operations](operations.md)).
