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
| Weekly update | GitHub Actions `update-db.yml` | Mondays 05:00 UTC |
| International ranks | GitHub Actions `update-international-ranking.yml` | Mondays 06:00 UTC |

The weekly update runs `downloader` → `build_db` → `wa_ranking --scope national`.
International ranks run separately an hour later because they make many
requests to worldathletics.org.

The Docker image contains only `app/`. The pipeline never runs on Railway.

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
