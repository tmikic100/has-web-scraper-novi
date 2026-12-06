# Database

Defined in `pipeline/build_db.py`:

- `SCHEMA_SQL` creates a new database.
- `ENSURE_SQL` runs on every build, adding later tables and columns with
  `IF NOT EXISTS`.

Flags are `SMALLINT` 0/1. Decimals are `DOUBLE PRECISION`.

## Tables

| Table | One row per | Unique key | Notes |
|---|---|---|---|
| `season` | year | `year` | |
| `club` | has.hr club, plus `IND` (unattached) | `short_name` | `is_public`: shown in the site's search lists (set by hand in production) |
| `athlete` | person | `(name_key, birth_year)` | `name_key` = upper case, no accents; `female` NULL until known |
| `athlete_alias` | spelling seen for an athlete | `(athlete_id, name_variant)` | for search by old/maiden names |
| `clubathlete` | athlete's club in a season | `(athlete_id, season_id)` | first club seen that season wins |
| `discipline` | event | `(name, female, indoor)` | `standard` = has a WA table; `higher_is_better` |
| `wapoint` | WA table entry | `(discipline_id, mark_value)` | mark → points, filled on first use of a discipline |
| `race` | physical result | (see below) | |
| `raceathlete` | athlete in a race | `(race_id, athlete_id)` | relays have one per runner; holds current ranks |
| `rank_snapshot` | rank change of a result | `(raceathlete_id, scrape_date)` or `(raceathlete_id, scrape_week)` | rank history |
| `wa_ranking_cache` | fetched WA toplist page | `key` | created by `wa_ranking.Cache` |
| `build_info` | setting | `key` | `data_version`: stamped by every build; the API caches per version |

## `race` columns worth knowing

| Column | Meaning |
|---|---|
| `mark`, `mark_value` | as printed ("1:02,15") and as a number (62.15 s or metres) |
| `wind`, `wind_assisted` | wind reading; wind over the limit |
| `exclude_from_ranking` | doesn't count for rankings or records (wind, irregular conditions, known source errors) |
| `info` | relays only: the team name ("AGRAM, ZAGREB"); NULL for individual results |
| `is_club_team` | 0 for national/regional team relays |
| `club_id` | relays only: the club behind the team name |
| `age_groups` | relays only: age-group tables listing it ("mj,jj,ss") |
| `wa_points` | WA points, NULL if the event has no WA table |

`race` has no unique constraint. Duplicates are prevented by the build's
`race_cache` (see [data pipeline](data-pipeline.md#no-duplicates)).

## Typical joins

- **One athlete's results:**
  `raceathlete → race → discipline`, plus `season`.
- **A club's roster in a season:**
  `clubathlete (club_id, season_id) → raceathlete → race`, with
  `race.season_id = clubathlete.season_id`.
- **Relays without runners** (before 2009) have no raceathlete rows. Find
  them through `race.club_id`.
