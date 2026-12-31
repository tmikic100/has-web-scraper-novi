"""Checks the national ranks (raceathlete.national_rank_*) against has.hr's
own season tables, which are the national rankings: one list per age group
and event, best first. A result's rank in an age group is its number in that
age group's list (equal marks share the first one's number), which build_db
should have stored in that age group's column. Every listed line is checked:
youth implements, road races, combined events, separate hand-timing lists
and relays (a relay's rank is on each of its runners). The check is that each
line landed on the right result in the database with the right number.

    py -m tools.check_ranks                    # current season, every table
    py -m tools.check_ranks --season 2025 --file jjm25.html --show 50

Reads whatever app/db.py points at (local SQLite unless DATABASE_URL is set;
for the local Postgres: DATABASE_URL=postgresql://hws:hws@localhost:5433/hws).
Read-only. Like tools/check_records.py it is an on-demand check, not a step
of the pipeline.
"""
import argparse
import sys
from collections import Counter, defaultdict
from datetime import date

from app import db
from pipeline.build_db import DATA_DIR, normalize_name_key
from pipeline.parse_tables import (
    FILENAME_RE, combined_event_name, normalize_discipline_name, normalize_mark, parse_file,
)
from pipeline.wa_ranking import NON_CLUB_SUFFIX

if sys.stdout.encoding.lower() != 'utf-8':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

BRACKET_BY_CODE = {'ss': 'senior', 'ms': 'u23', 'jj': 'u20', 'mj': 'u18', 'dd': 'u16', 'md': 'u14'}
RANK_SELECT = """ra.national_rank_senior AS senior, ra.national_rank_u23 AS u23,
               ra.national_rank_u20 AS u20, ra.national_rank_u18 AS u18,
               ra.national_rank_u16 AS u16, ra.national_rank_u14 AS u14"""


def key_mark(value):
    return None if value is None else round(value, 3)


def iso(d):
    return d.isoformat() if hasattr(d, 'isoformat') else d


def event_name(row):
    """Our discipline name for a has.hr row, as build_db names it (relays
    without the national-team suffix: has.hr lists them among the clubs)."""
    combined = combined_event_name(row.discipline)
    if combined:
        name = f'{combined} ({row.combined_version})' if row.combined_version else combined
    else:
        name = normalize_discipline_name(row.discipline, row.age_group_code)
    if row.gender == 'X':
        name += ' (mix)'
    return name


def base_name(name):
    return name[:-len(NON_CLUB_SUFFIX)] if name.endswith(NON_CLUB_SUFFIX) else name


def load_ours(conn, season):
    """Our results, keyed like the has.hr rows: individual by athlete, mark
    as printed and date (a hand-timing list repeats an athlete with "7,8"
    next to the electronic "7,80"), relays by gender, team, mark, date and
    venue."""
    individual, relays = {}, {}
    for r in conn.execute(f"""
        SELECT d.name AS discipline, d.indoor, a.name_key, a.birth_year, r.mark, r.date,
               {RANK_SELECT}
        FROM race r
        JOIN season s ON s.id = r.season_id
        JOIN discipline d ON d.id = r.discipline_id
        JOIN raceathlete ra ON ra.race_id = r.id
        JOIN athlete a ON a.id = ra.athlete_id
        WHERE s.year = ? AND r.info IS NULL
    """, (season,)).fetchall():
        individual[(r['discipline'], bool(r['indoor']), r['name_key'], r['birth_year'],
                    r['mark'], iso(r['date']))] = r
    for r in conn.execute(f"""
        SELECT d.name AS discipline, d.indoor, d.female, r.info, r.mark_value, r.date, r.city,
               ra.id AS raceathlete_id, {RANK_SELECT}
        FROM race r
        JOIN season s ON s.id = r.season_id
        JOIN discipline d ON d.id = r.discipline_id
        LEFT JOIN raceathlete ra ON ra.race_id = r.id
        WHERE s.year = ? AND r.info IS NOT NULL
    """, (season,)).fetchall():
        name = base_name(r['discipline'])
        relays[(name, bool(r['indoor']), bool(r['female']), r['info'], key_mark(r['mark_value']),
                iso(r['date']), r['city'])] = r
    return individual, relays


def listed_lines(rows):
    """[(row, event name)] for every ranked line (one with a position)."""
    return [(row, event_name(row)) for row in rows
            if row.position is not None and (row.is_relay or row.name is not None)]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--season', type=int, default=date.today().year)
    parser.add_argument('--file', help='only this season-table file, e.g. jjm26.html')
    parser.add_argument('--show', type=int, default=25, help='mismatches to print per kind')
    args = parser.parse_args()

    conn = db.connect(dict_rows=True)
    print(f'Database: {db.describe()}')
    individual, relays = load_ours(conn, args.season)

    season_dir = DATA_DIR / str(args.season)
    files = sorted(p for p in season_dir.iterdir() if FILENAME_RE.match(p.name))
    if args.file:
        files = [p for p in files if p.name == args.file]

    stats = Counter()
    problems = defaultdict(list)
    checked = []  # (kind, bracket, position, our row, where)
    numbers = defaultdict(set)  # (id(our row), bracket) -> has.hr numbers it is listed with
    for path in files:
        bracket = BRACKET_BY_CODE[FILENAME_RE.match(path.name).group(1).lower()]
        for row, name in listed_lines(parse_file(path)):
            position = row.position
            kind = 'relay' if row.is_relay else 'individual'
            if row.is_relay:
                our = relays.get((name, bool(row.indoor), row.gender == 'F', row.relay_team_name,
                                  key_mark(normalize_mark(row.mark_raw)), row.perf_date,
                                  row.location))
                who = row.relay_team_name
            else:
                our = individual.get((name, bool(row.indoor), normalize_name_key(row.name),
                                      row.birth_year, row.mark_raw, row.perf_date))
                who = f'{row.name} ({row.birth_year})'
            where = f'{path.name} {name} #{position} {who} {row.mark_raw}'
            if our is None:
                stats[f'{kind}: not found in DB'] += 1
                problems[f'{kind}: not found in DB'].append(where)
                continue
            checked.append((kind, bracket, position, our, where))
            numbers[(id(our), bracket)].add(position)

    for kind, bracket, position, our, where in checked:
        got = our[bracket]
        listed = numbers[(id(our), bracket)]
        if got == position:
            stats[f'{kind}: match'] += 1
        elif len(listed) > 1 and got == max(listed):
            # has.hr shows this result twice in the age group with
            # different numbers; build_db keeps the higher one.
            kind = 'has.hr lists it twice, different numbers (we use the higher)'
            stats[kind] += 1
            problems[kind].append(f'{where}: ours {got}')
        elif kind == 'relay' and our['raceathlete_id'] is None:
            stats['relay: no runners listed (nowhere to store a rank)'] += 1
        elif got is None:
            stats[f'{kind}: missing rank'] += 1
            problems[f'{kind}: missing rank'].append(f'{where}: ours none')
        else:
            stats[f'{kind}: wrong rank'] += 1
            problems[f'{kind}: wrong rank'].append(f'{where}: ours {got} (off by {got - position:+d})')

    print(f'Season {args.season}, {len(files)} files, national ranks vs has.hr positions:')
    for kind, n in sorted(stats.items()):
        print(f'  {kind}: {n}')
    for kind, lines in problems.items():
        print(f'\n{kind} ({len(lines)}):')
        for line in lines[:args.show]:
            print('  ' + line)
    conn.close()


if __name__ == '__main__':
    main()
