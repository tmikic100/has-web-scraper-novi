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

> **World/Europe ranks are switched off for now (December 2026).** Only
> national ranks are computed and shown until they have been fully debugged
> against has.hr. The code and the database columns are kept. To bring them
> back, set `INTERNATIONAL_RANKS = True` in both `pipeline/weekly_update.py`
> (runs the step) and `app/api.py` (returns the fields), then re-add the
> world/Europe columns in `docs/pages/athleteCareer.html` and
> `athleteSingleYear.html`. Check them with `tools/check_wa_ranks.py` first.

Each run ranks one season. Wind-assisted or irregular marks aren't ranked.

| Scope | Brackets | Source |
|---|---|---|
| national | senior, U23, U20, U18, U16, U14 | has.hr's season tables |
| world, Europe | senior, U23, U20, U18 | worldathletics.org toplists |

### National ranks (written by `build_db`)

has.hr's season tables are the national rankings: one list per age group and
event, best first. **A national rank is simply the result's number in that
list**, as has.hr lists it. Nothing is recomputed:

- `parse_tables.number_positions` numbers every ranked line of a list 1, 2,
  3, ... (equal marks share the first one's number: 1, 2, 2, 4). Lines under
  a wind-assisted or other condition flag aren't numbered, as on has.hr.
- `build_db` stores that number in the age group's column
  (`national_rank_senior` ... `_u14`) of the result the line belongs to, and
  clears every rank of the season first. A result has a rank only in the age
  groups whose list shows it ("Kugla (6 kg)" gets a U20 rank and no senior
  one), and an older result that's no longer the athlete's best has none.
- Each list is numbered on its own. Old seasons print separate electronic
  and hand-timing lists for an event (7,80 and 7,8): each line keeps its own
  list's number.
- **Relays:** each runner gets the team's number. The national team is in the
  clubs' lists. A relay without listed runners has nowhere to store a rank.
- has.hr occasionally lists the same result twice in one age group with
  different numbers (2002 mjm02 prints the U18 3000 m list twice, once with a
  runner missing; 2019's men's mixed 4x400 m lacks a team the women's has).
  The higher number wins: a missing line can only make the numbers below it
  smaller.
- `wa_ranking --scope national` only records rank history (`rank_snapshot`).

`tools/check_ranks.py` checks that every has.hr line landed on the right
result with the right number. For every season 2002-2026 every line matches,
except those four double listings and relays without runners.

### World/Europe ranks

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

- `check_ranks` should only report has.hr's own double listings (see above)
  and relays without runners. Anything else means a line was matched to the
  wrong result.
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
