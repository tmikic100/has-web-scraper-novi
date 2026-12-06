# Data pipeline

## 1. Download (`pipeline/downloader.py`)

| Function | Saves to | When |
|---|---|---|
| `download_all()` | `data/tablice_sezone/<year>/<file>` | weekly |
| `download_clubs()` | `data/tablice_sezone/klubovi/page_N.html` | weekly |
| `download_records()` | `data/tablice_sezone/rekordi/` | only via `tools/check_records.py` |

- **Finding files:** season-table links are read from has.hr's index page,
  not built from names, because the naming changed over the years.
- **Re-downloads:** files already on disk are skipped, except the current
  year's, which has.hr keeps appending to.
- **What's in git:** only the current year and the club directory are
  tracked (see `.gitignore`; bump the year every January).

## 2. Parse (`pipeline/parse_tables.py`)

`parse_file(path)` returns one `ParsedRow` per result.

### File formats

| Years | Format | Birth field |
|---|---|---|
| 2002 (`.txt`), 2003–2005 (`.htm`) | `<pre>` text | 4-digit year |
| 2006 onward | `<pre>` text | `DD.MM.YYYY` |
| 2002 `TMIn02.htm` / `TWIn02.htm` | HTML `<table>`, senior indoor | 2-digit year |

File names encode age group, sex, year and indoor: `ssm26.html` = senior men
2026 outdoor, `mjw25d.html` = U18 women 2025 indoor (see the
[glossary](glossary.md)).

### How lines are recognized

Lines are matched by content, not column position (column widths drift):

- `ROW_RE`: an individual result (mark, wind, name, birth, club, venue, date).
- `RELAY_RE`: a relay result (mark, team, venue, date). The runners'
  `"Name SURNAME (YYYY)"` line follows. There are no runners before 2009.
- A `"Category / Gender - Event"` line starts a new event section.
- `CONDITION_FLAG_PHRASES` lines ("vjetra / Wind assisted", "neregularni
  uvjeti", "izvan stadiona", "nema podataka o vjetru") mark the following
  results `exclude_from_ranking`. They're kept and shown, but don't count
  for rankings or records.

### Discipline names

has.hr spelled the same event many ways. `normalize_discipline_name` gives one
name per event:

- It keeps the Croatian half of the bilingual name.
- It drops thousands dots ("1.000 m" becomes "1000 m").
- It writes relays as `4x100m`.
- It normalizes hurdle annotations.

`DISCIPLINE_RAW_ALIASES` merges spellings that are the same spec in
consecutive years. Specs that really differ (hurdle heights, implement
weights) stay separate disciplines.

**Combined events** take their version from the line under the header:
"Sedmoboj (100m pr. 0,762m, vis, kugla 3kg, …)". So a U18 heptathlon never
competes with the senior one. Senior implements keep the plain name.

### Repairs for has.hr's own typos

All of these were found by comparing with has.hr's record lists
(`tools/check_records.py`):

| What | Where |
|---|---|
| Combined-event points with a thousands dot ("5.141", "4.047w") | `COMBINED_POINTS_RE` |
| A dot instead of ":" or "," in times ("2.20,61", "1:08.70") | `DOT_MINUTES_RE`, `DOT_DECIMAL_RE` |
| "1:16,51" in road races ≥ 5 km meaning 1:16:51 | `_repair_road_mark` |
| Wind typos ("+1.3", "-0:9", "*0,9", "-") | `_clean_wind` |
| Multi-day dates ("30.04./01.05.2005"): the last day is used | `DATE_RANGE_PREFIX` |
| No club column: the venue's first word taken as the club | `_resolve_club` |
| Relays filed under the wrong distance (impossible pace) | `implausible_relay`, `RELAY_PACE_RANGE` |
| Single impossible results, excluded from rankings and records | `SOURCE_ERRORS` |
| Single marks has.hr's record list has differently | `SOURCE_MARK_FIXES` |

The API also has a list of season-table results has.hr's record lists don't
accept (`RECORD_NOT_ACCEPTED` in `app/api.py`). They stay in rankings but are
never records.

To add a fix, prefer a hand-kept entry in one of these lists over a broader
rule. Then rebuild and rerun `tools/check_records.py`.

## 3. Build (`pipeline/build_db.py`)

`build()` loads every year folder, newest first. `Loader.load_row(row)` does
the following for each result:

1. **Discipline:** finds or creates the discipline by (name, female, indoor).
   - Mixed relays get the suffix "(mix)".
   - National-team relays ("REPREZENTACIJA…") get "- ne klubska".
2. **WA points:** `resolve_column` picks the WA column, then `Scorer.score`
   gives `race.wa_points` (see [rankings](rankings.md)).
3. **Individual result:**
   - The club code is checked against has.hr's club directory (unknown codes
     become `IND`).
   - The athlete is found or created by (name key, birth year). The spelling
     is stored as an alias.
   - The club membership for that season is recorded (first seen wins).
   - Then the race and its raceathlete row are added.
4. **Relay:**
   - The race is keyed by team name.
   - Its club is resolved from the team name (`club_for_team`).
   - It stores every age-group table that lists it (`race.age_groups`).
   - Each runner is linked through raceathlete.

### No duplicates

has.hr lists the same result once per age-group table the athlete qualifies
for. `race_cache` keys each physical result as follows:

- individual: (discipline, season, athlete, mark, date, venue)
- relay: (discipline, season, team, mark, date, venue)

A repeat reuses the race row, and `raceathlete`'s `UNIQUE(race_id,
athlete_id)` drops the repeated link. On an incremental run,
`load_existing_state` fills these caches from the database first.

## 4. Rank (`pipeline/wa_ranking.py`)

See [Points and rankings](rankings.md).
