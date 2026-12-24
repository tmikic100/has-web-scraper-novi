"""Checks the national ranks (raceathlete.national_rank_*) against has.hr's
own season tables, which are ranked lists: one line per athlete, best first,
younger athletes included in the older categories. has.hr's position for a
result = 1 + the number of results strictly better above it in its section
(ties share a position), which is exactly what wa_ranking.compute_national_ranks
should have stored in that category's column.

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
from pipeline.build_db import DATA_DIR, is_higher_is_better, normalize_name_key
from pipeline.parse_tables import (
    FILENAME_RE, combined_event_name, normalize_discipline_name, normalize_mark, parse_file,
)

if sys.stdout.encoding.lower() != 'utf-8':
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

BRACKET_BY_CODE = {'ss': 'senior', 'ms': 'u23', 'jj': 'u20', 'mj': 'u18', 'dd': 'u16', 'md': 'u14'}


def key_mark(value):
    return None if value is None else round(value, 3)


def load_ours(conn, season):
    """(discipline name, indoor, female, name_key, birth_year, mark) -> our row."""
    rows = conn.execute("""
        SELECT d.name AS discipline, d.indoor, d.female, d.standard, d.higher_is_better,
               a.name_key, a.birth_year, r.mark_value, ra.id AS raceathlete_id,
               ra.national_rank_senior AS senior, ra.national_rank_u23 AS u23,
               ra.national_rank_u20 AS u20, ra.national_rank_u18 AS u18,
               ra.national_rank_u16 AS u16, ra.national_rank_u14 AS u14
        FROM race r
        JOIN season s ON s.id = r.season_id
        JOIN discipline d ON d.id = r.discipline_id
        JOIN raceathlete ra ON ra.race_id = r.id
        JOIN athlete a ON a.id = ra.athlete_id
        WHERE s.year = ? AND r.info IS NULL
    """, (season,)).fetchall()
    ours = {}
    for r in rows:
        ours[(r['discipline'], bool(r['indoor']), bool(r['female']), r['name_key'],
              r['birth_year'], key_mark(r['mark_value']))] = r
    return ours


def expected_positions(rows):
    """has.hr section -> [(row, position)] for its ranked (non-excluded)
    individual lines, ties sharing a position."""
    by_section = defaultdict(list)
    for row in rows:
        if row.is_relay or row.exclude_from_ranking or row.name is None:
            continue
        by_section[(row.discipline, row.combined_version)].append(row)
    out = []
    for (discipline, _), section in by_section.items():
        higher = is_higher_is_better(normalize_discipline_name(discipline, section[0].age_group_code), None)
        values = [normalize_mark(r.mark_raw) for r in section]
        for row, value in zip(section, values):
            if value is None:
                continue
            better = sum(1 for v in values if v is not None and (v > value if higher else v < value))
            out.append((row, better + 1))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--season', type=int, default=date.today().year)
    parser.add_argument('--file', help='only this season-table file, e.g. jjm26.html')
    parser.add_argument('--show', type=int, default=25, help='mismatches to print per kind')
    args = parser.parse_args()

    conn = db.connect(dict_rows=True)
    print(f'Database: {db.describe()}')
    ours = load_ours(conn, args.season)

    season_dir = DATA_DIR / str(args.season)
    files = sorted(p for p in season_dir.iterdir() if FILENAME_RE.match(p.name))
    if args.file:
        files = [p for p in files if p.name == args.file]

    stats = Counter()
    problems = defaultdict(list)
    for path in files:
        code = FILENAME_RE.match(path.name).group(1).lower()
        bracket = BRACKET_BY_CODE[code]
        for row, position in expected_positions(parse_file(path)):
            if combined_event_name(row.discipline):
                continue  # combined events have no WA list: never ranked
            disc = normalize_discipline_name(row.discipline, row.age_group_code)
            key = (disc, bool(row.indoor), row.gender == 'F', normalize_name_key(row.name),
                   row.birth_year, key_mark(normalize_mark(row.mark_raw)))
            our = ours.get(key)
            where = f'{path.name} {disc} #{position} {row.name} ({row.birth_year}) {row.mark_raw}'
            if our is None:
                stats['not found in DB'] += 1
                problems['not found in DB'].append(where)
                continue
            if not our['standard']:
                stats['discipline not ranked (no WA table)'] += 1
                continue
            got = our[bracket]
            if got == position:
                stats['match'] += 1
            elif got is None:
                stats['missing rank'] += 1
                problems['missing rank'].append(f'{where}: ours none')
            else:
                stats['wrong rank'] += 1
                problems['wrong rank'].append(f'{where}: ours {got} (off by {got - position:+d})')

    print(f'Season {args.season}, {len(files)} files, national ranks vs has.hr positions:')
    for kind, n in stats.most_common():
        print(f'  {kind}: {n}')
    for kind, lines in problems.items():
        print(f'\n{kind} ({len(lines)}):')
        for line in lines[:args.show]:
            print('  ' + line)
    conn.close()


if __name__ == '__main__':
    main()
