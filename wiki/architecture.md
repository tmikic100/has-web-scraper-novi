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

The weekly update is one command, `python -m pipeline.weekly_update`:

1. Download this season's tables from has.hr.
2. Compare their sha256 fingerprint with the one the last successful run
   stored in `build_info` (`source_hashes`).
3. Nothing changed: stop. Nothing is written and worldathletics.org isn't
   contacted.
4. Something changed: `build_db --current-season` → national ranks →
   international ranks (about 3 h of worldathletics.org requests). The new
   fingerprint is stored only after all three succeed, so a failed run is
   redone the next week.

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
