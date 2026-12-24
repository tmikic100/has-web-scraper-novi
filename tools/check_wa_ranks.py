"""Checks the world/Europe ranks (raceathlete.world_rank_* and
europe_rank_* for senior, U20 and U18) against the rank WA itself shows for
the same athlete on the same toplist. U23 isn't checked: WA has no U23 list
(ours is derived from the senior list by date of birth). Our rank is computed from the has.hr mark (1 + marks strictly
better on WA's list), so when WA's mark for the athlete equals ours, the two
ranks must be equal.

    py -m tools.check_wa_ranks --discipline 100m --discipline Dalj
    py -m tools.check_wa_ranks --all          # every ranked event (slow)

Each athlete costs about one worldathletics.org request per list (the page
our rank points at, plus a neighbour if needed). Read-only on the database;
reads whatever app/db.py points at. On-demand check, not a pipeline step.
"""
import argparse
import sys
import time
from collections import Counter, defaultdict
from datetime import date

import requests
from bs4 import BeautifulSoup

from app import db
from pipeline.build_db import normalize_name_key
from pipeline.wa_ranking import (
    HEADERS, TOPLIST_URL, WIND_READING, parse_mark_value, resolve_wa_discipline,
)

if sys.stdout.encoding.lower() != 'utf-8':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

PAGE_SIZE = 100
# (label, column, WA regionType, WA region, WA ageCategory)
SCOPES = [
    (f'{where} {age}', f'{where}_rank_{age}', rtype, region, age)
    for age in ('senior', 'u20', 'u18')
    for where, rtype, region in (('world', 'world', None), ('europe', 'area', 'europe'))
]
_pages = {}


def wa_page(group, slug, gender, season, region_type, region, age, page):
    """[(rank, mark_value, name_key)] for one page of a toplist."""
    key = (group, slug, gender, season, region_type, region, age, page)
    if key not in _pages:
        params = {'regionType': region_type, 'timing': 'electronic', 'windReading': WIND_READING,
                  'page': page, 'bestResultsOnly': 'true', 'maxResultsByCountry': 'all',
                  'ageCategory': age}
        if region:
            params['region'] = region
        url = f'{TOPLIST_URL}/{group}/{slug}/outdoor/{gender}/{age}/{season}'
        for attempt in range(4):
            try:
                resp = requests.get(url, headers=HEADERS, params=params, timeout=60)
                resp.raise_for_status()
                break
            except requests.RequestException:
                if attempt == 3:
                    raise
                time.sleep(2 * (attempt + 1))
        time.sleep(0.3)
        table = BeautifulSoup(resp.text, 'html.parser').find('table', class_='records-table')
        rows = []
        for tr in (table.find('tbody').find_all('tr') if table and table.find('tbody') else []):
            cells = {td.get('data-th', '').strip(): td.get_text(' ', strip=True) for td in tr.find_all('td')}
            if cells.get('Competitor') and cells.get('Rank', '').isdigit():
                rows.append((int(cells['Rank']), parse_mark_value(cells.get('Mark', '')),
                             normalize_name_key(cells['Competitor'])))
        _pages[key] = rows
    return _pages[key]


def find_on_wa(group, slug, gender, season, region_type, region, age, name_key, our_rank):
    """WA's (rank, mark) for the athlete, searching the page our rank points
    at and its neighbours; None if not there."""
    home = (our_rank - 1) // PAGE_SIZE + 1
    for page in (home, home - 1, home + 1):
        if page < 1:
            continue
        for rank, mark, key in wa_page(group, slug, gender, season, region_type, region, age, page):
            if key == name_key:
                return rank, mark
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--season', type=int, default=date.today().year)
    parser.add_argument('--discipline', action='append', default=[], help="our name, e.g. 100m, Dalj")
    parser.add_argument('--all', action='store_true')
    args = parser.parse_args()
    if not args.discipline and not args.all:
        parser.error('pass --discipline NAME (repeatable) or --all')

    conn = db.connect(dict_rows=True)
    print(f'Database: {db.describe()}')
    rows = conn.execute("""
        SELECT a.name, a.name_key, d.name AS discipline, d.female, d.indoor, d.higher_is_better,
               r.mark, r.mark_value, ra.world_rank_senior, ra.europe_rank_senior,
               ra.world_rank_u20, ra.europe_rank_u20, ra.world_rank_u18, ra.europe_rank_u18
        FROM raceathlete ra
        JOIN race r ON r.id = ra.race_id
        JOIN athlete a ON a.id = ra.athlete_id
        JOIN discipline d ON d.id = r.discipline_id
        JOIN season s ON s.id = r.season_id
        WHERE s.year = ? AND (ra.world_rank_senior IS NOT NULL OR ra.europe_rank_senior IS NOT NULL
                              OR ra.world_rank_u20 IS NOT NULL OR ra.world_rank_u18 IS NOT NULL)
        ORDER BY d.name, d.female, ra.world_rank_senior
    """, (args.season,)).fetchall()
    if args.discipline:
        rows = [r for r in rows if r['discipline'] in args.discipline]
    # Only each athlete's current season best: older races keep the ranks
    # they had while they were the best (wa_ranking docstring).
    best = {}
    for r in rows:
        k = (r['name_key'], r['discipline'], r['female'], r['indoor'])
        b = best.get(k)
        if b is None or (r['mark_value'] > b['mark_value'] if r['higher_is_better']
                         else r['mark_value'] < b['mark_value']):
            best[k] = r
    rows = list(best.values())

    stats = Counter()
    by_event = defaultdict(Counter)
    for r in rows:
        wa = resolve_wa_discipline(r['discipline'], bool(r['indoor']))
        if wa is None:
            continue
        gender = 'women' if r['female'] else 'men'
        label = (f"{r['discipline']} {gender}{' indoor' if r['indoor'] else ''}: "
                 f"{r['name']} {r['mark']}")
        event = f"{r['discipline']} {gender}{' indoor' if r['indoor'] else ''}"
        for scope, col, region_type, region, age in SCOPES:
            ours = r[col]
            if ours is None:
                continue
            found = find_on_wa(wa[0], wa[1], gender, args.season, region_type, region, age,
                               r['name_key'], ours)
            if found is None:
                stats[f'{scope}: athlete not on WA list near our rank'] += 1
                by_event[event]['not found'] += 1
                print(f'  ? {label} {scope} ours {ours}: not found on WA near that rank')
                continue
            wa_rank, wa_mark = found
            same_mark = wa_mark is not None and abs(wa_mark - r['mark_value']) < 1e-6
            if wa_rank == ours:
                stats[f'{scope}: match'] += 1
                by_event[event]['match'] += 1
            elif not same_mark:
                stats[f'{scope}: differs, WA has another season best'] += 1
                by_event[event]['other best'] += 1
                print(f'  ~ {label} {scope} ours {ours}, WA {wa_rank} (WA mark {wa_mark})')
            else:
                stats[f'{scope}: WRONG (same mark, different rank)'] += 1
                by_event[event]['WRONG'] += 1
                print(f'  ! {label} {scope} ours {ours}, WA {wa_rank}')
    print('\nBy event (match / other best / not found / WRONG):')
    for event, c in sorted(by_event.items()):
        print(f"  {event}: {c['match']} / {c['other best']} / {c['not found']} / {c['WRONG']}")
    print('\nSummary:')
    for k, v in sorted(stats.items()):
        print(f'  {k}: {v}')
    conn.close()


if __name__ == '__main__':
    main()
