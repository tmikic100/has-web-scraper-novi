"""Step 4 of the weekly update: national, European and world ranks for each
individual result of a season. Written to raceathlete.*_rank_* (current
rank) and rank_snapshot (rank history, one row per run when it changed).

  python -m pipeline.wa_ranking --scope national        weekly, after build_db
  python -m pipeline.wa_ranking --scope international   weekly, separate workflow
  options: --season YEAR (default: this year), --discipline NAME, --test --test-week N

What gets ranked
- One season per run; only WA-scoreable individual events (HAS_TO_WA).
  Indoor 200 m and longer maps to WA's separate "Short Track" events
  (HAS_TO_WA_INDOOR); shorter sprints and field events use one WA event.
- Only each athlete's current season best. An older race keeps the ranks it
  got while it was the best, but gets no new snapshots.
- Wind-assisted / irregular marks (exclude_from_ranking) aren't ranked.

National ranks (compute_national_ranks) compare has.hr results with each
other; no WA involved. WA's Croatia list only holds ~30% of has.hr's
results (only marks submitted to WA), so it can't be the national source.

World / Europe ranks come from worldathletics.org toplists:
- senior, U20, U18 have real WA lists. senior is the open list: everyone gets
  a senior rank. U20/U18 lists are only checked for athletes of that age.
- U23 has no WA list: it's derived from the senior list by each row's date of
  birth (ages 20-22: BRACKET_MIN_AGE/BRACKET_MAX_AGE). Rows without a DOB
  count as senior only.
- Rank = 1 + number of list entries strictly better than our mark (ties share
  a rank); no name matching needed (scan_bracket_list).
- Cost gate: an athlete is only checked against world/Europe lists if their
  name appears on WA's (short) Croatia list at all.
- Scraped pages are cached in the wa_ranking_cache table (Cache); the current
  season is always fetched again.
"""

import argparse
import json
import re
import sys
import time
from collections import defaultdict
from datetime import date
from pathlib import Path

from app import db

import requests
from bs4 import BeautifulSoup

# Same name key as build_db, so WA and has.hr names match.
from pipeline.build_db import normalize_name_key, PROD_SCHEMA, TEST_SCHEMA

if sys.stdout.encoding.lower() != 'utf-8':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

BASE_DIR = Path(__file__).resolve().parent.parent
HEADERS = {"User-Agent": "Mozilla/5.0"}
TOPLIST_URL = "https://worldathletics.org/records/toplists"
WIND_READING = 'regular'

CURRENT_YEAR = date.today().year

# "Age <= N in the competition year" (birth_year >= season - N). Used for
# brackets without their own WA list: U23 internationally, all of them
# nationally.
BRACKET_MAX_AGE = {'u23': 22, 'u20': 19, 'u18': 17, 'u16': 15, 'u14': 13}
# U23 is the one bracket with a lower bound: ages 20-22 only, as in has.hr's
# "Mlađi seniori" tables and the European U23 Championships. (has.hr's U20
# and younger tables include younger athletes, so those have no minimum.)
BRACKET_MIN_AGE = {'u23': 20}
INTERNATIONAL_DERIVED_BRACKETS = {'u23'}


def in_bracket(bracket, birth_year, season_year):
    """True if someone born in birth_year belongs in `bracket` that season."""
    age = season_year - birth_year
    return BRACKET_MIN_AGE.get(bracket, 0) <= age <= BRACKET_MAX_AGE[bracket]


def eligible_brackets(birth_year, season_year):
    """The brackets an athlete can be ranked in. 'senior' always (it's the
    open list); the others by birth year. Unknown birth year -> senior only."""
    brackets = {'senior'}
    if birth_year is None:
        return brackets
    for bracket in BRACKET_MAX_AGE:
        if in_bracket(bracket, birth_year, season_year):
            brackets.add(bracket)
    return brackets


# Our discipline.name (outdoor, WA-scoreable) -> WA toplist (group slug,
# event slug), taken from worldathletics.org/records/toplists' event list.
HAS_TO_WA = {
    '50m': ('sprints', '50-metres'),
    '55m': ('sprints', '55-metres'),
    '60m': ('sprints', '60-metres'),
    '100m': ('sprints', '100-metres'),
    '200m': ('sprints', '200-metres'),
    '300m': ('sprints', '300-metres'),
    '400m': ('sprints', '400-metres'),
    '500m': ('sprints', '500-metres'),
    '600m': ('middlelong', '600-metres'),
    '800m': ('middlelong', '800-metres'),
    '1000m': ('middlelong', '1000-metres'),
    '1500m': ('middlelong', '1500-metres'),
    'Milja': ('middlelong', 'one-mile'),
    '2000m': ('middlelong', '2000-metres'),
    '2000 m zapreke': ('middlelong', '2000-metres-steeplechase'),
    '3000m': ('middlelong', '3000-metres'),
    '3000 m zapreke': ('middlelong', '3000-metres-steeplechase'),
    '5000m': ('middlelong', '5000-metres'),
    '10000m': ('middlelong', '10000-metres'),
    '50 m prepone': ('hurdles', '50-metres-hurdles'),
    '55 m prepone': ('hurdles', '55-metres-hurdles'),
    '60 m prepone': ('hurdles', '60-metres-hurdles'),
    '100 m prepone': ('hurdles', '100-metres-hurdles'),
    '110 m prepone': ('hurdles', '110-metres-hurdles'),
    '400 m prepone': ('hurdles', '400-metres-hurdles'),
    'Dalj': ('jumps', 'long-jump'),
    'Vis': ('jumps', 'high-jump'),
    'Motka': ('jumps', 'pole-vault'),
    'Troskok': ('jumps', 'triple-jump'),
    'Kugla': ('throws', 'shot-put'),
    'Disk': ('throws', 'discus-throw'),
    'Kladivo': ('throws', 'hammer-throw'),
    'Koplje': ('throws', 'javelin-throw'),
    '5 km (cesta)': ('road-running', '5-kilometres'),
    '10 km (cesta)': ('road-running', '10-kilometres'),
    'Polumaraton': ('road-running', 'half-marathon'),
    'Maraton': ('road-running', 'marathon'),
    '5 km hodanje (cesta)': ('race-walks', '5-kilometres-race-walk'),
    '10 km hodanje (cesta)': ('race-walks', '10-kilometres-race-walk'),
    '20 km hodanje (cesta)': ('race-walks', '20-kilometres-race-walk'),
    '35 km hodanje (cesta)': ('race-walks', '35-kilometres-race-walk'),
    '3000 m hodanje': ('race-walks', '3000-metres-race-walk'),
    '5000 m hodanje': ('race-walks', '5000-metres-race-walk'),
    '10000 hodanje': ('race-walks', '10000-metres-race-walk'),
}

# Indoor (discipline.indoor = 1) events that are a separate "Short Track"
# event on WA: 200 m and longer. Anything not listed uses HAS_TO_WA either way.
HAS_TO_WA_INDOOR = {
    '200m': ('sprints', '200-metres-short-track'),
    '300m': ('sprints', '300-metres-short-track'),
    '400m': ('sprints', '400-metres-short-track'),
    '500m': ('sprints', '500-metres-short-track'),
    '600m': ('middlelong', '600-metres-short-track'),
    '800m': ('middlelong', '800-metres-short-track'),
    '1000m': ('middlelong', '1000-metres-short-track'),
    '1500m': ('middlelong', '1500-metres-short-track'),
    'Milja': ('middlelong', 'one-mile-short-track'),
    '2000m': ('middlelong', '2000-metres-short-track'),
    '3000m': ('middlelong', '3000-metres-short-track'),
    '2 milje': ('middlelong', 'two-miles-short-track'),
    '5000m': ('middlelong', '5000-metres-short-track'),
    '3000 m hodanje': ('race-walks', '3000-metres-race-walk-short-track'),
}


def resolve_wa_discipline(discipline_name, indoor):
    """(WA group slug, WA event slug) for a discipline, or None if WA has no
    equivalent (e.g. combined events)."""
    if indoor and discipline_name in HAS_TO_WA_INDOOR:
        return HAS_TO_WA_INDOOR[discipline_name]
    return HAS_TO_WA.get(discipline_name)


_MONTHS = {m: i + 1 for i, m in enumerate(
    ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'])}


def parse_dob(text):
    """Parses WA's "DD MON YYYY" date-of-birth text (e.g. "05 MAY 1990")
    into ISO "YYYY-MM-DD" format, or None if the text doesn't match."""
    m = re.match(r'(\d{1,2})\s+([A-Za-z]{3})\s+(\d{4})', text.strip())
    if not m:
        return None
    day, mon, year = m.groups()
    month = _MONTHS.get(mon.upper())
    if not month:
        return None
    return f"{year}-{month:02d}-{int(day):02d}"


def parse_mark_value(mark):
    """WA's mark text ('10.23', '1:02.15') -> seconds or metres. has.hr's
    comma format is parse_tables.normalize_mark."""
    mark = mark.strip()
    if not mark or mark == '-':
        return None
    if ':' in mark:
        parts = mark.split(':')
        try:
            total = float(parts[-1])
            for i, part in enumerate(reversed(parts[:-1])):
                total += int(part) * (60 ** (i + 1))
            return total
        except ValueError:
            return None
    try:
        return float(mark)
    except ValueError:
        return None


def parse_toplist_rows(html):
    """Parses a records-table page into rank-ordered rows. Matched on the
    td[data-th=...] attributes rather than column position, since the WIND
    column (and others) aren't present for every discipline."""
    soup = BeautifulSoup(html, 'html.parser')
    table = soup.find('table', class_='records-table')
    if table is None or table.find('tbody') is None:
        return []
    rows = []
    for tr in table.find('tbody').find_all('tr'):
        cells = {}
        for td in tr.find_all('td'):
            # data-th labels each cell with its column; columns differ by
            # event (no WIND for field events), so match on it, not position.
            key = (td.get('data-th') or '').strip()
            cells[key] = td.get_text(' ', strip=True)
        name = cells.get('Competitor', '').strip()
        if not name:
            continue
        rows.append({
            'name_key': normalize_name_key(name),
            'mark_value': parse_mark_value(cells.get('Mark', '')),
            'dob': parse_dob(cells.get('DOB', '')),
        })
    return rows


class Cache:
    """WA toplist pages already fetched, stored in the wa_ranking_cache table
    of the same schema (so --test gets its own). A --fresh build_db wipes it
    too. Past seasons never change, so their pages are reused forever."""

    TABLE = 'wa_ranking_cache'

    def __init__(self, conn):
        self.conn = conn
        self.conn.execute(f'CREATE TABLE IF NOT EXISTS "{self.TABLE}" (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        self.conn.commit()
        self.data = {
            row['key']: json.loads(row['value'])
            for row in self.conn.execute(f'SELECT key, value FROM "{self.TABLE}"')
        }
        self._dirty = set()

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value
        self._dirty.add(key)

    def save(self):
        if not self._dirty:
            return
        rows = [(key, json.dumps(self.data[key], ensure_ascii=False)) for key in self._dirty]
        self.conn.executemany(
            f'INSERT INTO "{self.TABLE}"(key, value) VALUES (?, ?) '
            f'ON CONFLICT (key) DO UPDATE SET value = excluded.value',
            rows,
        )
        self.conn.commit()
        self._dirty.clear()


def fetch_page(group, slug, gender, age_category, season, region_type, region, page, best_only):
    """One page of one WA toplist, retried up to 4 times (2s, 4s, 6s, 8s)."""
    url = f"{TOPLIST_URL}/{group}/{slug}/outdoor/{gender}/{age_category}/{season}"
    params = {
        'regionType': region_type,
        'timing': 'electronic',
        # Legal marks only: 'all' also lists wind-assisted marks (+2.0 m/s
        # and over), which WA's official toplists leave out and which would
        # rank our (legal) marks too low in sprints, hurdles and LJ/TJ.
        'windReading': WIND_READING,
        'page': page,
        'bestResultsOnly': str(best_only).lower(),
        'maxResultsByCountry': 'all',
        'ageCategory': age_category,
    }
    if region:
        params['region'] = region
    last_error = None
    for attempt in range(4):
        try:
            resp = requests.get(url, headers=HEADERS, params=params, timeout=60)
            resp.raise_for_status()
            return parse_toplist_rows(resp.text)
        except requests.RequestException as e:
            last_error = e
            print(f"    WARN fetch failed (attempt {attempt + 1}/4): {e}", flush=True)
            time.sleep(2 * (attempt + 1))
    # A real network failure stops the run instead of looking like "end of list".
    raise last_error


def scan_bracket_list(cache, force_refresh, group, slug, gender, age_category, season,
                       region_type, region, pending):
    """Pages through ONE WA list (senior, u20 or u18) from the top until every
    pending race has a rank or the list ends (WA returns an empty page past
    the end).

    rank = 1 + entries strictly better than our mark, counted per bracket.
    The list's own bracket counts every row; on the senior list, derived
    brackets (u23/u16/u14) only count rows whose DOB puts them in it.

    pending: raceathlete_id -> {mark_value, higher_is_better, brackets}
    Returns (raceathlete_id -> {bracket: rank}, every name_key seen).
    """
    # The pending marks, grouped by the bracket they need a rank in.
    by_bracket = defaultdict(list)
    for raceathlete_id, info in pending.items():
        for b in info['brackets']:
            by_bracket[b].append({
                'raceathlete_id': raceathlete_id,
                'mark_value': info['mark_value'],
                'higher_is_better': info['higher_is_better'],
                'resolved': False,
            })

    results = defaultdict(dict)
    seen_name_keys = set()
    counts = {b: 0 for b in by_bracket}
    unresolved_total = sum(len(v) for v in by_bracket.values())
    total_pending = unresolved_total
    page = 1
    # Keep paging through the WA list until either every pending entry has
    # been resolved (unresolved_total hits 0) or we run out of pages
    # (handled by the `if not rows: break` below).
    while unresolved_total > 0:
        # One cache entry per page of each list.
        cache_key = json.dumps(
            [group, slug, gender, age_category, season, region_type, region, page, WIND_READING],
            sort_keys=True)
        cached = cache.get(cache_key)
        rows = None if force_refresh else cached
        if rows is None:
            rows = fetch_page(group, slug, gender, age_category, season, region_type, region, page, True)
            cache.set(cache_key, rows)
            time.sleep(0.3)  # be polite to worldathletics.org's servers
        if page == 1 or page % 5 == 0 or not rows:
            src = 'cache' if (rows is cached and cached is not None) else 'fetch'
            print(f"      {region or 'world'}/{age_category} page {page} ({src}): "
                  f"{unresolved_total}/{total_pending} unresolved", flush=True)
        if not rows:
            # Past the last page.
            break
        for row in rows:
            seen_name_keys.add(row['name_key'])
            row_brackets = set()
            if age_category in by_bracket:
                row_brackets.add(age_category)
            if age_category == 'senior':
                row_birth_year = int(row['dob'][:4]) if row['dob'] else None
                if row_birth_year is not None:
                    for bracket in BRACKET_MAX_AGE:
                        if bracket in by_bracket and in_bracket(bracket, row_birth_year, season):
                            row_brackets.add(bracket)
            row_mark = row['mark_value']
            for b in row_brackets:
                if row_mark is not None:
                    for entry in by_bracket[b]:
                        if entry['resolved']:
                            continue
                        target = entry['mark_value']
                        strictly_better = (row_mark > target) if entry['higher_is_better'] else (row_mark < target)
                        if not strictly_better:
                            # First row that isn't better: everyone counted so
                            # far ranks above us.
                            entry['resolved'] = True
                            results[entry['raceathlete_id']][b] = counts[b] + 1
                            unresolved_total -= 1
                counts[b] += 1
        page += 1
    return dict(results), seen_name_keys


def scan_scope(cache, force_refresh, group_slug, disc_slug, gender, season_year,
                region_type, region, athlete_info, derived_brackets):
    """All of one scope's lists (world, Europe, or the Croatia gate): the
    senior list (with derived brackets), then the u20 and u18 lists for
    athletes of those ages. Returns the same shape as scan_bracket_list.

    athlete_info: athlete_id -> {name_key, brackets, higher_is_better, races}
    derived_brackets: brackets to derive from the senior list
    (INTERNATIONAL_DERIVED_BRACKETS, or none for the Croatia gate).
    """
    combined_results = defaultdict(dict)
    seen_name_keys = set()

    # --- Pass 1: the 'senior' list, which also yields the derived brackets ---
    senior_pending = {}
    for info in athlete_info.values():
        # Only derive brackets this athlete is old/young enough for.
        brackets = {'senior'} | (info['brackets'] & derived_brackets)
        for r in info['races']:
            senior_pending[r['raceathlete_id']] = {
                'mark_value': r['mark_value'],
                'higher_is_better': info['higher_is_better'],
                'brackets': brackets,
            }
    senior_results, senior_seen = scan_bracket_list(
        cache, force_refresh, group_slug, disc_slug, gender, 'senior', season_year,
        region_type, region, senior_pending)
    for rid, d in senior_results.items():
        combined_results[rid].update(d)
    seen_name_keys |= senior_seen

    # --- Pass 2 & 3: the native u20 and u18 lists, only for eligible athletes ---
    for native_bracket in ('u20', 'u18'):
        pending = {}
        for info in athlete_info.values():
            if native_bracket not in info['brackets']:
                continue
            for r in info['races']:
                pending[r['raceathlete_id']] = {
                    'mark_value': r['mark_value'],
                    'higher_is_better': info['higher_is_better'],
                    'brackets': {native_bracket},
                }
        if not pending:
            continue
        res, seen = scan_bracket_list(
            cache, force_refresh, group_slug, disc_slug, gender, native_bracket, season_year,
            region_type, region, pending)
        for rid, d in res.items():
            combined_results[rid].update(d)
        seen_name_keys |= seen

    return dict(combined_results), seen_name_keys


def compute_national_ranks(athlete_info):
    """National ranks: every has.hr result against the others in the same
    discipline, gender and season, per bracket (all brackets by birth year).
    Ties share a rank.

    athlete_info: one discipline/gender group (same higher_is_better).
    Returns raceathlete_id -> {bracket: rank}.
    """
    if not athlete_info:
        return {}
    higher_is_better = next(iter(athlete_info.values()))['higher_is_better']
    by_bracket = defaultdict(list)
    for info in athlete_info.values():
        for r in info['races']:
            for b in info['brackets']:
                by_bracket[b].append((r['raceathlete_id'], r['mark_value']))

    results = defaultdict(dict)
    for bracket, entries in by_bracket.items():
        entries.sort(key=lambda e: e[1], reverse=higher_is_better)
        rank = 0
        prev_mark = None
        for i, (raceathlete_id, mark) in enumerate(entries):
            # Ties share a rank (1, 2, 2, 4).
            if mark != prev_mark:
                rank = i + 1
                prev_mark = mark
            results[raceathlete_id][bracket] = rank
    return dict(results)


def get_target_rows(conn, season_year, discipline_name=None):
    """Every rankable individual result of the season: standard (WA-scored)
    discipline, has a mark, not excluded (wind etc.). One row per result;
    season-best selection happens in process_ranking. Gender comes from the
    discipline (d.female), which is always right for individual events."""
    # (? IS NULL OR d.name = ?): optional discipline filter.
    return conn.execute("""
        SELECT ra.id AS raceathlete_id, a.id AS athlete_id, a.name_key, a.birth_year,
               r.mark_value, d.higher_is_better, d.female, d.indoor,
               d.id AS discipline_id, d.name AS discipline_name
        FROM race r
        JOIN raceathlete ra ON ra.race_id = r.id
        JOIN athlete a ON a.id = ra.athlete_id
        JOIN discipline d ON d.id = r.discipline_id
        JOIN season s ON s.id = r.season_id
        WHERE s.year = ? AND d.standard = 1
          AND r.info IS NULL AND r.mark_value IS NOT NULL AND r.exclude_from_ranking = 0
          AND (? IS NULL OR d.name = ?)
    """, (season_year, discipline_name, discipline_name)).fetchall()


NATIONAL_SNAPSHOT_COLS = [
    'national_rank_senior', 'national_rank_u23', 'national_rank_u20',
    'national_rank_u18', 'national_rank_u16', 'national_rank_u14',
]
INTERNATIONAL_SNAPSHOT_COLS = [
    'world_rank_senior', 'world_rank_u23', 'world_rank_u20', 'world_rank_u18',
    'europe_rank_senior', 'europe_rank_u23', 'europe_rank_u20', 'europe_rank_u18',
]


def fetch_latest_snapshots(conn, raceathlete_ids):
    """Latest rank_snapshot row per raceathlete (highest id), to skip writing
    a snapshot identical to the previous one."""
    if not raceathlete_ids:
        return {}
    placeholders = ','.join('?' * len(raceathlete_ids))
    rows = conn.execute(f"""
        SELECT rs.* FROM rank_snapshot rs
        JOIN (
            SELECT raceathlete_id, MAX(id) AS max_id
            FROM rank_snapshot
            WHERE raceathlete_id IN ({placeholders})
            GROUP BY raceathlete_id
        ) latest ON latest.max_id = rs.id
    """, raceathlete_ids).fetchall()
    return {row['raceathlete_id']: row for row in rows}


def _unchanged(latest_row, cols, new_values):
    """True if every one of `cols` (in the same order as `new_values`) in
    the existing snapshot row already matches -- i.e. writing a new
    snapshot this run would be a pure duplicate of the last one on file."""
    if latest_row is None:
        return False  # never snapshotted before -- always write the first one
    return all(latest_row[col] == val for col, val in zip(cols, new_values))


# --- National ranks ----------------------------------------------------------
# has.hr's season tables are the national rankings: one list per age group
# and event, best first. A result's national rank in an age group is simply
# its number in that age group's list (equal marks share a number), and none
# where that list doesn't show it. build_db writes these while loading the
# tables (parse_tables.number_positions, build_db.Loader.write_ranks), so
# every listed line -- youth implements, road races, combined events,
# separate hand-timing lists, relays (each runner gets the team's place) --
# carries exactly has.hr's number. This step only records rank history.
NON_CLUB_SUFFIX = ' - ne klubska'


def compute_season_national_ranks(conn, season_year, discipline_name=None):
    """{raceathlete_id: {bracket: rank}} for one season: the national ranks
    build_db wrote, which are exactly the results' positions in has.hr's
    season tables (see build_db.Loader.write_ranks)."""
    rows = conn.execute("""
        SELECT ra.id AS raceathlete_id,
               ra.national_rank_senior AS senior, ra.national_rank_u23 AS u23,
               ra.national_rank_u20 AS u20, ra.national_rank_u18 AS u18,
               ra.national_rank_u16 AS u16, ra.national_rank_u14 AS u14
        FROM race r
        JOIN raceathlete ra ON ra.race_id = r.id
        JOIN discipline d ON d.id = r.discipline_id
        JOIN season s ON s.id = r.season_id
        WHERE s.year = ? AND (? IS NULL OR d.name = ? OR d.name = ?)
          AND COALESCE(ra.national_rank_senior, ra.national_rank_u23, ra.national_rank_u20,
                       ra.national_rank_u18, ra.national_rank_u16, ra.national_rank_u14) IS NOT NULL
    """, (season_year, discipline_name, discipline_name,
          None if discipline_name is None else discipline_name + NON_CLUB_SUFFIX)).fetchall()
    brackets = ('senior', 'u23', 'u20', 'u18', 'u16', 'u14')
    return {r['raceathlete_id']: {b: r[b] for b in brackets if r[b] is not None} for r in rows}


def process_national(conn, season_year, discipline_name=None, scrape_date=None, scrape_week=None):
    """Records one season's national ranks (written by build_db) in
    rank_snapshot: a row for each result whose ranks changed."""
    ranks = compute_season_national_ranks(conn, season_year, discipline_name)
    values = {rid: tuple(r.get(b) for b in ('senior', 'u23', 'u20', 'u18', 'u16', 'u14'))
              for rid, r in ranks.items()}

    if scrape_date is not None:
        conflict_cols, conflict_where = "raceathlete_id, scrape_date", "scrape_date IS NOT NULL"
    else:
        conflict_cols, conflict_where = "raceathlete_id, scrape_week", "scrape_week IS NOT NULL"
    ids = list(values)
    latest = {}
    for i in range(0, len(ids), 5000):
        latest.update(fetch_latest_snapshots(conn, ids[i:i + 5000]))
    snapshot_rows = [(rid, scrape_date, scrape_week) + v for rid, v in values.items()
                     if not _unchanged(latest.get(rid), NATIONAL_SNAPSHOT_COLS, v)]
    if snapshot_rows:
        conn.executemany(f"""
            INSERT INTO rank_snapshot(
                raceathlete_id, scrape_date, scrape_week,
                national_rank_senior, national_rank_u23, national_rank_u20,
                national_rank_u18, national_rank_u16, national_rank_u14
            ) VALUES (?,?,?, ?,?,?,?,?,?)
            ON CONFLICT({conflict_cols}) WHERE {conflict_where} DO UPDATE SET
                national_rank_senior = excluded.national_rank_senior,
                national_rank_u23 = excluded.national_rank_u23,
                national_rank_u20 = excluded.national_rank_u20,
                national_rank_u18 = excluded.national_rank_u18,
                national_rank_u16 = excluded.national_rank_u16,
                national_rank_u14 = excluded.national_rank_u14
        """, snapshot_rows)
    conn.commit()
    print(f"Season {season_year}: {len(values)} results with a national rank "
          f"({len(snapshot_rows)} changed).", flush=True)


def process_ranking(conn, cache, season_year, force_refresh, group_limit=None, discipline_name=None,
                     scrape_date=None, scrape_week=None, scope='all'):
    """Ranks one season: groups results by (discipline, gender, indoor),
    ranks each group and writes the ranks.

    scrape_date (real runs) or scrape_week (--test) tags the rank_snapshot
    rows written.

    scope: 'national' (no network), 'international' (world/Europe, many
    worldathletics.org requests) or 'all'. Each scope only writes its own
    columns, so the two weekly workflows never overwrite each other."""
    if scope in ('national', 'all'):
        process_national(conn, season_year, discipline_name, scrape_date, scrape_week)
    if scope == 'national':
        return
    # National ranks are done above (process_national); the per-event loop
    # below is world/Europe only.
    do_national = False
    do_international = True
    target_rows = get_target_rows(conn, season_year, discipline_name)
    print(f"Season {season_year}: {len(target_rows)} individual results to check.", flush=True)

    disc_groups = defaultdict(lambda: defaultdict(list))
    for row in target_rows:
        key = (row['discipline_id'], row['discipline_name'], row['female'], row['indoor'])
        disc_groups[key][row['athlete_id']].append(row)

    group_items = list(disc_groups.items())
    if group_limit is not None:
        group_items = group_items[:group_limit]

    total_written = 0
    for i, ((discipline_id, discipline_name, female, indoor), athletes) in enumerate(group_items, 1):
        # No WA equivalent (e.g. road walks): national ranks only.
        wa_disc = resolve_wa_discipline(discipline_name, indoor)
        gender = 'women' if female else 'men'

        athlete_info = {}
        for athlete_id, races in athletes.items():
            higher_is_better = races[0]['higher_is_better']
            # Only the current season best is ranked (module docstring).
            best_race = max(
                races,
                key=lambda r: r['mark_value'] if higher_is_better else -r['mark_value'],
            )
            athlete_info[athlete_id] = {
                'name_key': races[0]['name_key'],
                'brackets': eligible_brackets(races[0]['birth_year'], season_year),
                'higher_is_better': higher_is_better,
                'races': [best_race],
            }

        race_count = sum(len(a['races']) for a in athlete_info.values())
        env = 'indoor' if indoor else 'outdoor'
        print(f"  [{i}/{len(group_items)}] {discipline_name} {gender} ({env}, "
              f"{wa_disc[1] if wa_disc else 'no WA list'}): "
              f"{len(athlete_info)} athletes / {race_count} races", flush=True)

        # National ranking: pure has.hr-vs-has.hr comparison, no network call.
        national_results = {}
        if do_national:
            national_results = compute_national_ranks(athlete_info)
            print(f"    national (has.hr-derived): {len(national_results)}/{race_count} races ranked", flush=True)

        world_results, europe_results = {}, {}
        if do_international and wa_disc is not None:
            group_slug, disc_slug = wa_disc
            # Croatia list only as a gate: who does WA know at all?
            _, seen_names = scan_scope(
                cache, force_refresh, group_slug, disc_slug, gender, season_year,
                'countries', 'cro', athlete_info, set(),
            )
            gated_athlete_ids = {aid for aid, info in athlete_info.items() if info['name_key'] in seen_names}
            print(f"    presence gate (WA cro list): {len(gated_athlete_ids)}/{len(athlete_info)} "
                  f"athletes recognized", flush=True)

            if gated_athlete_ids:
                # World/Europe lists are long; only check recognized athletes.
                gated_info = {aid: athlete_info[aid] for aid in gated_athlete_ids}
                gated_race_count = sum(len(a['races']) for a in gated_info.values())
                world_results, _ = scan_scope(
                    cache, force_refresh, group_slug, disc_slug, gender, season_year,
                    'world', None, gated_info, INTERNATIONAL_DERIVED_BRACKETS,
                )
                print(f"    world: resolved {len(world_results)}/{gated_race_count} races", flush=True)
                europe_results, _ = scan_scope(
                    cache, force_refresh, group_slug, disc_slug, gender, season_year,
                    'area', 'europe', gated_info, INTERNATIONAL_DERIVED_BRACKETS,
                )
                print(f"    europe: resolved {len(europe_results)}/{gated_race_count} races", flush=True)

        # Each entry keeps the raw per-scope dicts (rather than a flattened
        # tuple) so the UPDATE/INSERT statements below can each pick out
        # just their own scope's columns.
        updates = []
        for info in athlete_info.values():
            for r in info['races']:
                raceathlete_id = r['raceathlete_id']
                nat = national_results.get(raceathlete_id, {})
                w = world_results.get(raceathlete_id, {})
                eu = europe_results.get(raceathlete_id, {})
                if not nat and not w and not eu:
                    continue
                updates.append((raceathlete_id, nat, w, eu))

        written = 0
        national_updates, international_updates = [], []
        if do_national:
            # Only national columns, so it can't clear international ranks.
            national_updates = [(raceathlete_id, nat) for raceathlete_id, nat, w, eu in updates if nat]
            conn.executemany("""
                UPDATE raceathlete SET
                    national_rank_senior = ?, national_rank_u23 = ?, national_rank_u20 = ?,
                    national_rank_u18 = ?, national_rank_u16 = ?, national_rank_u14 = ?
                WHERE id = ?
            """, [
                (nat.get('senior'), nat.get('u23'), nat.get('u20'), nat.get('u18'),
                 nat.get('u16'), nat.get('u14'), raceathlete_id)
                for raceathlete_id, nat in national_updates
            ])
            written += len(national_updates)
        if do_international:
            # Only world/europe columns, so it can't clear national ranks.
            international_updates = [(raceathlete_id, w, eu) for raceathlete_id, nat, w, eu in updates if (w or eu)]
            conn.executemany("""
                UPDATE raceathlete SET
                    world_rank_senior = ?, world_rank_u23 = ?, world_rank_u20 = ?, world_rank_u18 = ?,
                    europe_rank_senior = ?, europe_rank_u23 = ?, europe_rank_u20 = ?, europe_rank_u18 = ?
                WHERE id = ?
            """, [
                (w.get('senior'), w.get('u23'), w.get('u20'), w.get('u18'),
                 eu.get('senior'), eu.get('u23'), eu.get('u20'), eu.get('u18'), raceathlete_id)
                for raceathlete_id, w, eu in international_updates
            ])
            written += len(international_updates)

        # Upsert per scope: a national and an international run can write the
        # same snapshot (raceathlete, date/week); each only sets its own
        # columns. The conflict target is whichever partial unique index
        # (see build_db.SCHEMA_SQL) applies to this run.
        if scrape_date is not None:
            conflict_cols, conflict_where = "raceathlete_id, scrape_date", "scrape_date IS NOT NULL"
        else:
            conflict_cols, conflict_where = "raceathlete_id, scrape_week", "scrape_week IS NOT NULL"

        # Skip a snapshot identical to the previous one, so an unchanged rank
        # is stored once, not every week. (raceathlete's current-rank columns
        # above are always updated.) Fetched once, before either insert:
        # otherwise the international check would compare with the national
        # row just inserted this run.
        latest = fetch_latest_snapshots(conn, list({
            raceathlete_id
            for raceathlete_id, _ in national_updates
        } | {
            raceathlete_id
            for raceathlete_id, _, _ in international_updates
        }))

        if do_national and national_updates:
            national_snapshot_rows = [
                (raceathlete_id, scrape_date, scrape_week,
                 nat.get('senior'), nat.get('u23'), nat.get('u20'), nat.get('u18'),
                 nat.get('u16'), nat.get('u14'))
                for raceathlete_id, nat in national_updates
                if not _unchanged(
                    latest.get(raceathlete_id), NATIONAL_SNAPSHOT_COLS,
                    (nat.get('senior'), nat.get('u23'), nat.get('u20'), nat.get('u18'),
                     nat.get('u16'), nat.get('u14')),
                )
            ]
            if national_snapshot_rows:
                conn.executemany(f"""
                    INSERT INTO rank_snapshot(
                        raceathlete_id, scrape_date, scrape_week,
                        national_rank_senior, national_rank_u23, national_rank_u20,
                        national_rank_u18, national_rank_u16, national_rank_u14
                    ) VALUES (?,?,?, ?,?,?,?,?,?)
                    ON CONFLICT({conflict_cols}) WHERE {conflict_where} DO UPDATE SET
                        national_rank_senior = excluded.national_rank_senior,
                        national_rank_u23 = excluded.national_rank_u23,
                        national_rank_u20 = excluded.national_rank_u20,
                        national_rank_u18 = excluded.national_rank_u18,
                        national_rank_u16 = excluded.national_rank_u16,
                        national_rank_u14 = excluded.national_rank_u14
                """, national_snapshot_rows)
        if do_international and international_updates:
            international_snapshot_rows = [
                (raceathlete_id, scrape_date, scrape_week,
                 w.get('senior'), w.get('u23'), w.get('u20'), w.get('u18'),
                 eu.get('senior'), eu.get('u23'), eu.get('u20'), eu.get('u18'))
                for raceathlete_id, w, eu in international_updates
                if not _unchanged(
                    latest.get(raceathlete_id), INTERNATIONAL_SNAPSHOT_COLS,
                    (w.get('senior'), w.get('u23'), w.get('u20'), w.get('u18'),
                     eu.get('senior'), eu.get('u23'), eu.get('u20'), eu.get('u18')),
                )
            ]
            if international_snapshot_rows:
                conn.executemany(f"""
                    INSERT INTO rank_snapshot(
                        raceathlete_id, scrape_date, scrape_week,
                        world_rank_senior, world_rank_u23, world_rank_u20, world_rank_u18,
                        europe_rank_senior, europe_rank_u23, europe_rank_u20, europe_rank_u18
                    ) VALUES (?,?,?, ?,?,?,?, ?,?,?,?)
                    ON CONFLICT({conflict_cols}) WHERE {conflict_where} DO UPDATE SET
                        world_rank_senior = excluded.world_rank_senior,
                        world_rank_u23 = excluded.world_rank_u23,
                        world_rank_u20 = excluded.world_rank_u20,
                        world_rank_u18 = excluded.world_rank_u18,
                        europe_rank_senior = excluded.europe_rank_senior,
                        europe_rank_u23 = excluded.europe_rank_u23,
                        europe_rank_u20 = excluded.europe_rank_u20,
                        europe_rank_u18 = excluded.europe_rank_u18
                """, international_snapshot_rows)

        # Commit after every group: a crash in a long run keeps what's done.
        conn.commit()
        cache.save()
        total_written += written

    print(f"Season {season_year}: wrote ranks for {total_written} results.", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--season', type=int, default=CURRENT_YEAR,
                         help='season year to process (default: current year)')
    parser.add_argument('--group-limit', type=int, default=None,
                         help='debug: only process the first N discipline/gender groups')
    parser.add_argument('--discipline', type=str, default=None,
                         help='debug: only process this discipline.name (e.g. "100m"), for a fast, '
                              'easy-to-hand-verify test slice instead of the whole season')
    parser.add_argument('--test', action='store_true',
                         help='rank the "test_build" SQLite database (see build_db --test) '
                              'instead of the real data; it has its own scrape cache')
    parser.add_argument('--test-week', type=int,
                         help="required with --test: tag this run's rank_snapshot rows with "
                              "scrape_week=N instead of today's date")
    parser.add_argument('--scope', choices=('national', 'international', 'all'), default='all',
                         help='which ranks to compute (default: all). "national" needs no network; '
                              '"international" (world/Europe) makes many worldathletics.org requests. '
                              'Each scope only writes its own columns, so they can run separately.')
    args = parser.parse_args()

    if args.test and args.test_week is None:
        parser.error('--test requires --test-week (tag this run\'s rank_snapshot rows with '
                      'which test week they belong to)')
    if args.test_week is not None and not args.test:
        parser.error('--test-week requires --test')
    if args.test and db.is_postgres():
        parser.error('--test only runs against local SQLite -- unset DATABASE_URL '
                     '(Postgres is production-only)')

    schema = TEST_SCHEMA if args.test else PROD_SCHEMA
    conn = db.connect(schema, dict_rows=True)
    cache = Cache(conn)
    try:
        # Past seasons are final, so cached pages are trusted; the current
        # season is always fetched again.
        process_ranking(conn, cache, args.season, force_refresh=(args.season == CURRENT_YEAR),
                         group_limit=args.group_limit, discipline_name=args.discipline,
                         scrape_date=None if args.test else date.today().isoformat(),
                         scrape_week=args.test_week if args.test else None, scope=args.scope)
    finally:
        cache.save()
        conn.close()


if __name__ == '__main__':
    main()
