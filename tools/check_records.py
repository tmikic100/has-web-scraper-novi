"""Sanity check: our national records (api._compute_records over the whole
database) against has.hr's national record lists, which are always right --
every difference is something to fix on our side.

    py -m tools.check_records                 # download has.hr's lists, then compare
    py -m tools.check_records --no-download   # reuse data/tablice_sezone/rekordi/
    py -m tools.check_records --all           # also list matches

Reads whatever database app/db.py points at (local SQLite unless DATABASE_URL is
set); it only reads. Not part of the regular scrape/build: the database is
built from the season tables alone, this just shows where it differs.

Not counted as differences:
  - records before 2002, the first season table we have;
  - national-team relays ("REPREZENTACIJA"), never a club's record -- our
    line shows the best club relay instead;
  - has.hr's extra holders of an equalled record ("="), where we show the
    first holder only.
"""
import argparse
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

from app import api
from app import db
from pipeline import downloader
from tools.gen_record_events import CATS, record_label
from pipeline.parse_tables import RECORDS_FILENAME_RE, normalize_mark, parse_records_page
from app.record_events import HAS_EVENTS

RECORDS_DIR = Path(__file__).resolve().parent.parent / 'data' / 'tablice_sezone' / 'rekordi'
FIRST_SEASON = '2002'
FIELD_EVENT_RE = re.compile(r'boj|Dalj|Vis|Motka|Troskok|Kugla|Disk|Koplje|Kladivo|Vortex|sat[ia]?$')


def _short(mark):
    return (mark or '').replace(' ', '').replace('km', '').rstrip('m')


def compare(conn, path, show_matches):
    m = RECORDS_FILENAME_RE.match(path.name)
    code, female, indoor = m[1], m[2] == 'w', bool(m[3])
    category = CATS[code]
    ours = {r['discipline']: r for r in api._compute_records(conn, female=female, category=category)
            if bool(r['indoor']) == indoor}
    found = Counter()
    lines = []
    seen = set()
    national = set()  # events whose has.hr record is a national-team relay
    rows = [row for row in parse_records_page(path) if not row.best_performance]
    # (event, mark) -> every date has.hr lists it on (equalled records)
    has_dates = defaultdict(set)
    for row in rows:
        has_dates[(row.event, _short(row.mark_raw))].add(row.perf_date)
    for row in rows:
        names = HAS_EVENTS.get((code, female, indoor, row.event))
        label = record_label(code, female, indoor, row.event, names) if names else row.event
        hand = api._second_line(label, {'higher_is_better': bool(FIELD_EVENT_RE.search(label)),
                                        'mark': row.mark_raw})
        if hand and f'{label} ({hand})' in ours:
            label = f'{label} ({hand})'
        seen.add((label, _short(row.mark_raw)))
        holder = row.name or row.team
        has_text = f'{label}: {row.mark_raw} {holder} {row.perf_date}'
        o = ours.get(label)
        value = normalize_mark(row.mark_raw)
        if row.team and row.team.upper().startswith('REPREZENTACIJA'):
            found['national-team relay (not a club record)'] += 1
            national.add(label)
            continue
        if o is not None and value is not None and abs(o['mark_value'] - value) < 1e-6:
            dates = has_dates[(row.event, _short(row.mark_raw))]
            if str(o['date']) == row.perf_date:
                kind = 'match'
            elif str(o['date']) in dates:
                kind = 'equalled, we show the first holder'
            elif min(dates) < FIRST_SEASON:
                kind = 'before our data (2002)'
            else:
                kind = 'SAME MARK, DIFFERENT DATE'
        elif row.perf_date < FIRST_SEASON:
            kind = 'before our data (2002)'
        elif o is None:
            kind = 'MISSING: we have no record'
        else:
            hib = bool(FIELD_EVENT_RE.search(label))
            better = o['mark_value'] > value if hib else o['mark_value'] < value
            kind = 'OURS BETTER' if better else 'HAS.HR BETTER'
        found[kind] += 1
        if kind.isupper() or kind.split(':')[0].isupper() or show_matches:
            ours_text = f"{o['mark']} {o['athlete_name']} {o['date']}" if o else '-'
            lines.append(f'  {kind:36} has.hr {has_text}   | ours {ours_text}')
    # The other way round: a record line of ours for an event has.hr has no
    # record in (differing marks in its events are reported above).
    has_labels = {label for label, _ in seen} - national
    for label, o in ours.items():
        if label in has_labels or (label, _short(o['mark'])) in seen:
            continue
        if label in national:
            found['our best club relay (has.hr: national team)'] += 1
        else:
            found['OURS NOT ON HAS.HR'] += 1
            lines.append(f"  {'OURS NOT ON HAS.HR':36} ours {label}: {o['mark']} {o['athlete_name']} {o['date']}")
    return found, lines


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--no-download', action='store_true', help='reuse the last download (data/tablice_sezone/rekordi/)')
    parser.add_argument('--all', action='store_true', help='also list matching records')
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    if not args.no_download:
        downloader.download_records()
    pages = sorted(RECORDS_DIR.glob('rekordi_*.html'))
    if not pages:
        parser.error(f'no record lists in {RECORDS_DIR} -- run without --no-download')
    conn = db.connect(dict_rows=True)
    totals = Counter()
    try:
        for path in pages:
            found, lines = compare(conn, path, args.all)
            totals.update(found)
            if lines:
                print(f'\n{path.name}')
                print('\n'.join(lines))
    finally:
        conn.close()
    print('\nSummary:')
    for kind, n in sorted(totals.items(), key=lambda item: (not item[0][0].isupper(), item[0])):
        print(f'  {kind:40} {n}')


if __name__ == '__main__':
    main()
