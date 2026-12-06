# API (`app/api.py`)

FastAPI, plain SQL, no ORM. Every endpoint opens its own connection
(`get_conn()`) and closes it in `finally`. FastAPI's own interactive docs are
at `/docs` on a running API.

## Public endpoints

| Endpoint | Returns | Used by |
|---|---|---|
| `GET /health` | `{"status": "ok"}` after a real database query | Railway health check |
| `GET /version` | current data version (see [Caching](#caching)) | `data-cache.js` |
| `GET /seasons` | years with data, newest first | year dropdowns |
| `GET /visibility` | fingerprint of which clubs are shown | `data-cache.js` (cache invalidation) |
| `GET /athletes/list` | `{id, name, label}` for every athlete; when clubs are hidden, only athletes whose latest club is shown | athlete search (cached in the browser) |
| `GET /clubs/list` | `{short_name, name, label}` for shown clubs | club search |
| `GET /athletes/search?name=&exact=` | athletes by current name or any alias | — |
| `GET /athletes/{id}/career` | athlete + every result, with rank history | athleteCareer page |
| `GET /athletes/{id}/{year}` | athlete + that season's results | athleteSingleYear page |
| `GET /clubs/{club}/statistics?year=&v=` | the club's WA-points ranking for a season | clubStatistics page |
| `GET /clubs/{club}/records/all?year=&v=` | all 12 record tables (category × sex), split outdoor/indoor | clubRecords page |
| `GET /clubs/{club}/records?category=&female=&year=` | one category's club records | — (kept for direct use) |

With `ADMIN_ENABLED=1` (local testing only), the list endpoints accept
`?club=XXX` and answer as if only that club were shown. The admin page's
"Preview" sets a cookie, and `data-cache.js` turns it into this parameter.
Without the flag, the parameter is ignored.

### Club statistics

`_individual_best_scores` (each athlete's best WA-points result per
discipline) plus `_relay_best_scores` (the club's best relay per discipline,
national teams excluded), ranked together with shared ranks for ties.

### Club records

The rules are in [Club records](club-records.md). The code is in two steps:

- `_record_candidates` runs the queries once and returns every legal result.
- `_pick_records` picks one category's records from them.

`_compute_all_records` runs the first step once and the second for all six
categories, which is what makes `/records/all` cheap. With `club_id=None` you
get national records as far as our data goes; `tools/check_records.py` uses
that.

## Caching

The data only changes when the weekly build runs, or when the API is
redeployed.

- **Version:** the build stamps `build_info.data_version`, and the API adds a
  hash of its own code. `GET /version` returns the result.
- **Server:** club records and club statistics are kept in memory per
  version (`cached()`). The first request after a build or deploy computes
  them (about 1 s for a club); later ones take milliseconds.
- **Browser:** a request with `?v=<current version>` is sent with
  `Cache-Control: immutable`, so the browser keeps it until the version
  changes, which also changes the URL. The athlete/club search lists in
  localStorage are refreshed on a version change too.
- **Compression:** responses are gzip-compressed (club records go from
  160 KB to 17 KB).

The build also runs `ANALYZE`. Without up-to-date planner statistics, the
club-records query took about 8 s instead of 0.6 s.

## Admin endpoints (local testing only)

These routes only exist when the API runs with `ADMIN_ENABLED=1`. Production
never sets it, so the deployed API has no `/admin` at all, and production's
shown clubs are set in the database instead (see
[Operations](operations.md#which-clubs-the-site-shows)).

Single admin account, no user table (`app/auth.py`):

- The password is stored as a PBKDF2 hash in environment variables.
- Login returns an HMAC-signed token valid for a week.
- The token is sent as `Authorization: Bearer <token>`.

| Endpoint | Does |
|---|---|
| `POST /admin/login` | password → token |
| `GET /admin/clubs` | every club with its `is_public` flag |
| `PATCH /admin/clubs/{club}/visibility` | set one club's `is_public` |
| `POST /admin/clubs/show-all` | make every club public |
| `POST /admin/clubs/{club}/show-only` | make only this club public |

`club.is_public` only affects the lists (`/clubs/list`, `/athletes/list`).
Statistics and records still work for any club code. When only one club is
public, the club pages skip the club search and show that club directly.

Environment variables: `ADMIN_PASSWORD_SALT`, `ADMIN_PASSWORD_HASH` and
`ADMIN_TOKEN_SECRET`. Generate all three with
`python -m app.auth <password>`. Without them, login always fails.

## Configuration

| Variable | Effect |
|---|---|
| `DATABASE_URL` | Postgres URL; unset → `data/athletics.db` |
| `ATHLETICS_SCHEMA` | `public` (default) or `test_build` (fixture data) |
| `ADMIN_ENABLED` | `1` adds the admin routes and the `?club=` preview; local testing only |
| `ADMIN_PASSWORD_SALT`, `ADMIN_PASSWORD_HASH`, `ADMIN_TOKEN_SECRET` | admin login, see above |

CORS allows every origin, because the data is public. Without
`ADMIN_ENABLED` it only allows GET.
