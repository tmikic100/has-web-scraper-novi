# Athletics DB

Croatian athletics results from has.hr (the Croatian Athletics Federation),
loaded into a database every week, served by a small API and shown on a
static website: athlete careers, club statistics (World Athletics points) and
club records.

```
has.hr → pipeline/ (download → parse → build → rank) → Postgres → app/ (API) → docs/ (website)
```

**Documentation: [wiki/](wiki/README.md)**, covering architecture, data
pipeline, database, API, club-record rules, rankings, website, operations
and a glossary of has.hr terms.

## Repo layout

```
app/         the API Railway deploys (api.py, auth.py, db.py, record_events.py)
pipeline/    the weekly update: downloader, parse_tables, build_db, wa_scoring, wa_ranking
tools/       run by hand: check_records, gen_record_events, pull/push_production, serve_docs
data/        has.hr raw files, test fixtures, WA scoring cache, local databases
docs/        the website (GitHub Pages)
wiki/        documentation
```

## Quick start (local)

```
pip install -r requirements.txt
python -m tools.pull_production       # or: python -m pipeline.downloader && python -m pipeline.build_db --fresh
uvicorn app.api:app --reload          # API on http://127.0.0.1:8000
python -m tools.serve_docs 8080       # website on http://127.0.0.1:8080
```

Without `DATABASE_URL` everything runs on SQLite in `data/`. See
[wiki/operations.md](wiki/operations.md) for the rest.
