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

- **National ranks** need no network. WA's Croatia list only holds about 30%
  of has.hr's results, so it can't be the source.
- **World/Europe:**
  - senior, U20 and U18 use WA's own lists. U23 is derived from the senior
    list using each row's date of birth.
  - Rank = 1 + entries strictly better than our mark (ties share a rank).
  - An athlete is only checked against the long world/Europe lists if WA's
    short Croatia list knows their name at all (cost gate).
  - Fetched pages are cached in the `wa_ranking_cache` table. The current
    season is always fetched again.

### Where ranks are stored

- `raceathlete.national_rank_*`, `world_rank_*`, `europe_rank_*`: the
  current rank.
- `rank_snapshot`: one row per run **when the rank changed**, tagged with the
  run date (or `scrape_week` in test mode). This is the rank history the API
  returns as `rank_history`.

National and international runs each write only their own columns. That's why
they can also run on their own (`update-international-ranking.yml`, manual).
