# Operations

All commands run from the repo root.

## Local setup

```
pip install -r requirements.txt
```

Without `DATABASE_URL` everything uses SQLite in `data/`. Two ways to get data:

```
python -m tools.pull_production      # copy production into data/athletics.db (read-only on production)
# or build it from has.hr yourself:
python -m pipeline.downloader
python -m pipeline.build_db --fresh
```

`pull_production` needs production credentials. Run it as
`railway run --service Postgres py -m tools.pull_production`, or set
`PROD_DATABASE_URL`.

Run the site:

```
uvicorn app.api:app --reload         # API on :8000
python -m tools.serve_docs 8080      # website on :8080, uses the local API
```

To use the admin page locally, start the API with `ADMIN_ENABLED=1` and the
three `ADMIN_*` login variables from `python -m app.auth <password>`. The Admin
link and the admin page only work when the site is opened from localhost.

## Commands

| Command | Does |
|---|---|
| `python -m pipeline.weekly_update` | the weekly run: ask has.hr which of this year's tables changed, stop if none, else load just those (`--force`, `--check-only`) |
| `python -m pipeline.weekly_update --year 2026` | the same for one specific season (in January: last year's late results) |
| `python -m pipeline.weekly_update --initial` | set up an empty database: every season, from scratch (`--yes` to wipe one that has data) |
| `python -m pipeline.downloader` | download has.hr season tables + club directory |
| `python -m pipeline.downloader --current-season` | same, this calendar year's tables only (weekly workflow) |
| `python -m pipeline.build_db` | add new results (incremental) |
| `python -m pipeline.build_db --current-season` | add new results from this year's folder only (`--year 2025` for another one; `--files ssm25.html ...` for just some tables) |
| `python -m pipeline.build_db --fresh` | rebuild from scratch |
| `python -m pipeline.wa_ranking --scope national` | national ranks for this season |
| `python -m pipeline.wa_ranking --scope international` | world/Europe ranks (slow, many web requests) |
| `python -m tools.check_records` | compare our records with has.hr's lists |
| `python -m tools.check_ranks` | compare national ranks with has.hr's season-table positions |
| `python -m tools.check_wa_ranks --discipline NAME` | compare world/Europe senior ranks with WA's own |
| `python -m tools.push_production --yes` | replace production's data with the local build (see Deploying) |
| `python -m tools.gen_record_events` | regenerate `app/record_events.py` |
| `python -m app.auth <password>` | print admin login env vars (local testing) |

## Test mode

A small synthetic dataset for trying incremental loading and rank history.
It's SQLite only, written to `data/athletics_test_build.db`.

```
python -m pipeline.build_db --test --test-week 1
python -m pipeline.wa_ranking --test --test-week 1 --scope national
python -m pipeline.build_db --test --test-week 2     # week 2's has.hr page
...
ATHLETICS_SCHEMA=test_build uvicorn app.api:app      # API on the test data
```

Fixtures live in `data/test_data/`. Add `snapshots/weekN_ssm26.html` to
simulate more weeks.

## Local Postgres

Production runs Postgres 18, which behaves differently from SQLite in some
places. For example, DATE columns come back as `datetime.date`, which caused
the duplicate-races bug in December 2026. Before a pipeline change goes to
Railway, run it against a local Postgres 18. You need Docker Desktop
([docker-compose.yml](../docker-compose.yml)).

```
docker compose up -d db                  # Postgres on localhost:5433 (hws/hws)
py -m tools.local_pg load                # copy data/athletics.db into it
py -m tools.local_pg status              # row counts + data version

# point any tool at it (PowerShell: $env:DATABASE_URL = "...")
DATABASE_URL=postgresql://hws:hws@localhost:5433/hws py -m pipeline.build_db --current-season
DATABASE_URL=postgresql://hws:hws@localhost:5433/hws uvicorn app.api:app

# the exact image the Railway cron runs
docker compose run --rm pipeline                                   # full weekly_update
docker compose run --rm pipeline python -m pipeline.weekly_update --check-only

docker compose down                      # stop; data kept (add -v to wipe)
```

To test against what's live, first pull production into SQLite
(`railway run --service Postgres py -m tools.pull_production`), then run
`load`. `tools.local_pg` only connects to localhost, so it can never write to
production. Run `load` again whenever you want a clean copy. An incremental
`build_db --current-season` right after a load should report
`new races inserted this run: 0`, apart from results that are genuinely new.

## Deploying

A push to `master` deploys:

- **API:** Railway builds the `Dockerfile` (the image contains `app/` only).
- **Website:** GitHub Pages serves `docs/`.

The data side runs on its own schedule (Mondays; see "Weekly update on
Railway" below).

**Needs a production rebuild:** changes to the schema in `SCHEMA_SQL`, or
changes to discipline names. Plain additions in `ENSURE_SQL` don't. Running
`build_db --fresh` straight against production takes hours (several network
round trips per result line), so build locally and copy it up:

```
python -m pipeline.build_db --fresh                  # local rebuild (~20 s)
python -m pipeline.wa_ranking --scope national       # national ranks travel along
python -m tools.check_records --no-download          # compare with has.hr
railway run --service Postgres py -m tools.pull_production       # backup first (see note)
railway run --service Postgres py -m tools.push_production --staging-only   # trial
railway run --service Postgres py -m tools.push_production --yes            # ~20 s
```

- **How the push works:** `push_production` fills a staging schema, then
  swaps it into `public` in one transaction. It keeps production's
  `wa_ranking_cache` and the clubs' `is_public` settings.
- **The backup step overwrites your local database:** `pull_production`
  writes to `data/athletics.db`, so move your local build aside first and
  rename the pulled file.
- **What a rebuild loses:** results has.hr no longer shows (beaten season
  bests of the current season), the rank history, and world/Europe ranks
  until the next international run.

API service settings (Dockerfile, `/health` check, watch paths) are in
`.railway/railway.ts`; see "Railway configuration" below.

Railway environment: `DATABASE_URL` (reference to the Postgres service) only.
Don't set `ADMIN_ENABLED` there: production has no admin.
GitHub Actions secret: `DATABASE_URL` (the public proxy URL).

## Railway configuration (`.railway/railway.ts`)

Everything on Railway (Postgres and its volume, the API service, the
`weekly-update` cron service) is described in `.railway/railway.ts`, Railway's
Infrastructure as Code. It replaced `railway.json`, which Railway stopped
reading on 2027-01-01. Variables (`DATABASE_URL`, ...) are *not* in the file;
they're set in Railway.

```
npm install                  # once: Railway's SDK (needs Node 22+)
railway config plan          # what would change on Railway, read-only
railway config apply         # make Railway match the file (asks first)
```

- **Change a setting:** edit the file, `plan`, then `apply`, and commit the
  file. A change made in the dashboard shows up in the next `plan` as a
  difference; bring it back into the file with `railway config pull`.
- **Removing a resource from the file deletes it on `apply`.** That includes
  Postgres and its volume. Read the plan before applying.
- **Don't add a `railway.json` back:** a root `railway.json` is applied to
  every service built from the repo, which once made `weekly-update` build
  the API image.

## Weekly update on Railway

GitHub starts scheduled workflows hours late (8–11 h on this repo), so the
weekly update runs as a Railway cron service, `weekly-update`, which starts
on time and reaches Postgres over the private network.

Its settings are in `.railway/railway.ts` (above):

| Setting | Value |
|---|---|
| Source | this repo, `master` |
| Dockerfile path | `Dockerfile.pipeline` (runs `python -m pipeline.weekly_update` and exits) |
| Cron schedule | `0 5 * * 1` (Monday 05:00 UTC) |
| Restart policy | Never |
| Watch paths | `app/**`, `pipeline/**`, `requirements.txt`, `Dockerfile.pipeline` |
| Variables | `DATABASE_URL` = `${{Postgres.DATABASE_URL}}` (private URL), `RAILWAY_DOCKERFILE_PATH` = `Dockerfile.pipeline` |
| Region | EU West, next to Postgres |

Useful commands:

```
railway cron list --service weekly-update          # recent runs, status, duration
railway cron run --service weekly-update --yes     # run now, off schedule
railway logs --service weekly-update               # output of the last run
```

A run's log ends with either "Nothing new on has.hr" or "Done; 2026
fingerprint saved." Railway starts a cron run only if the previous one has exited, so a
slow international ranking can't overlap the next week's run.

The GitHub workflow `update-db.yml` is for manual runs only, with a "year"
option (empty = the current year) and a "force" option. Don't start it while
a Railway run is going: two builds at once would both insert the same new
results.

## Which clubs the site shows

The site exists mainly to show AK Agram (`AGR`). Which clubs appear in the
club and athlete search lists is the `club.is_public` column. In production
it's changed by hand in the database: Railway's Postgres console, or
`railway connect postgres`.

```sql
UPDATE club SET is_public = (short_name = 'AGR');   -- only Agram
UPDATE club SET is_public = TRUE;                   -- every club
SELECT short_name, name FROM club WHERE is_public;  -- what's shown now
```

With exactly one club shown, the club pages skip the club search and open
that club directly, and the athlete search only lists athletes whose latest
club is that club. Records and statistics still include everyone who ran for
the club in a given season, even if they've moved on since (e.g. a former
Agram athlete's Agram-era records).
New clubs from has.hr's directory start as shown (`DEFAULT TRUE`), so after
"only Agram", run the first statement again if a new club appears. The
website's list cache picks up the change on the next page load (`/visibility`).
It doesn't need a deploy.

## Checking records against has.hr

```
python -m tools.check_records                 # downloads has.hr's 24 record lists first
python -m tools.check_records --no-download   # reuse the last download
python -m tools.check_records --all           # also print matches
```

It only reads, so pointing `DATABASE_URL` at production checks production.
Every line it reports is one of:

| Result | Meaning |
|---|---|
| match | same mark and date |
| equalled, we show the first holder | has.hr lists several holders of the same mark |
| before our data (2002) | the record predates our first season table |
| national-team relay / our best club relay | fine: national teams aren't club records, so we show the best club relay |
| **HAS.HR BETTER** | we're missing the result or have a different mark |
| **MISSING: we have no record** | we have nothing for that event |
| **SAME MARK, DIFFERENT DATE** | date typo in a season table |
| **OURS BETTER** | we have a mark has.hr doesn't accept (→ `RECORD_NOT_ACCEPTED` or `SOURCE_ERRORS`) |
| **OURS NOT ON HAS.HR** | a record of ours in an event where has.hr lists none |

Upper-case results are the ones to look at.

Fix differences with the hand-kept lists in `pipeline/parse_tables.py` or
`app/api.py` (see [data pipeline](data-pipeline.md#repairs-for-hashrs-own-typos)).
Then rebuild locally and run the check again.

## Yearly chores

- **January:** has.hr keeps adding late results to the finished season for a
  while. Run GitHub → Actions → **Update database** with year = last year
  (`weekly_update --year 2026`) now and then; it only loads tables that
  changed. The Monday run switches to the new year by itself and does
  nothing until has.hr publishes its first table.
- **January:** in `.gitignore`, change `!data/tablice_sezone/2026/` to the new
  year once has.hr publishes it.
- **When has.hr adds a record event:** run `tools/check_records`, then
  `tools/gen_record_events`. Add a line to its hand-made tables if the event
  name alone doesn't say which discipline it is.
