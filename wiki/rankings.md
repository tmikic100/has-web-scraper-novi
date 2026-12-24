# Points and rankings

## WA points (`pipeline/wa_scoring.py`)

- **When:** the build scores every result as it loads it and stores the
  points in `race.wa_points`.
- **Event → column:** `resolve_column(has.hr event, gender, age group, indoor)`
  picks the WA table column. It gives none (no points) for events WA has no
  table for: youth hurdle heights, implement weights, most medley relays, and
  the pentathlon outside senior/U23 women.
- **Scoring:** `Scorer.score(gender, column, mark)` looks the mark up. A mark
  between two table rows gets the **lower** score (WA's rule).
- **Where the tables come from:** `data/wa_scoring_cache.json` (in git).
  Parsing the WA PDF again (`load_tables(rebuild=True)`) needs `pypdf` and the
  PDF in `data/`, which isn't in git.

Club statistics rank a season's best WA-points results (see [API](api.md)).

## Ranks (`pipeline/wa_ranking.py`)

Each run ranks one season. Only individual results in WA-scored events are
ranked, and only each athlete's **current season best**. Wind-assisted or
irregular marks aren't ranked.

| Scope | Brackets | Source |
|---|---|---|
| national | senior, U23, U20, U18, U16, U14 | has.hr results against each other, by birth year |
| world, Europe | senior, U23, U20, U18 | worldathletics.org toplists |

- **Age brackets** go by birth year. U20 and younger include younger
  athletes, as has.hr's tables do. **U23 is ages 20-22 only**, matching
  has.hr's "Mlađi seniori" tables and the European U23 Championships.
- **National ranks** need no network. WA's Croatia list only holds about 30%
  of has.hr's results, so it can't be the source. Events without a WA list
  (road walks, for example) still get national ranks.
- **World/Europe:**
  - senior, U20 and U18 use WA's own lists. U23 is derived from the senior
    list using each row's date of birth.
  - The lists are fetched with legal wind only (`windReading=regular`), as
    on WA's official toplists. With `all`, wind-assisted marks pushed our
    sprint and jump ranks down by hundreds of places.
  - Rank = 1 + entries strictly better than our mark (ties share a rank).
  - An athlete is only checked against the long world/Europe lists if WA's
    short Croatia list knows their name at all (cost gate).
  - Fetched pages are cached in the `wa_ranking_cache` table. The current
    season is always fetched again.

### Checking ranks

Both checks are on demand and read-only. Run them against the local Postgres
after a test run (see operations.md, "Local Postgres").

```
py -m tools.check_ranks                         # national ranks vs has.hr's season-table positions
py -m tools.check_wa_ranks --discipline 100m    # world/Europe senior ranks vs WA's own rank
```

- `check_ranks` should only report results that has.hr has changed since we
  loaded them, such as an athlete renamed on has.hr whose old copy is still in
  our database.
- `check_wa_ranks` reports "WA has another season best" when WA lists a
  different mark for the athlete than has.hr does. That isn't an error: we rank
  the has.hr mark.

### Where ranks are stored

- `raceathlete.national_rank_*`, `world_rank_*`, `europe_rank_*`: the
  current rank.
- `rank_snapshot`: one row per run **when the rank changed**, tagged with the
  run date (or `scrape_week` in test mode). This is the rank history the API
  returns as `rank_history`.

National and international runs each write only their own columns. That's why
they can also run on their own (`update-international-ranking.yml`, manual).
