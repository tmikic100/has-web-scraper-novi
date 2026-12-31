"""The database update in one command: the Railway cron service
`weekly-update` (Dockerfile.pipeline) runs the normal mode every Monday.

Three modes:

  python -m pipeline.weekly_update                 current year (the weekly run)
  python -m pipeline.weekly_update --year 2026     one specific season, e.g. in
                                                   January, to pick up the last
                                                   results has.hr adds to the
                                                   finished season
  python -m pipeline.weekly_update --initial       set up an empty database:
                                                   every season, from scratch

Current year / --year, as few requests and writes as possible:
  1. Ask has.hr for each of the season's tables with If-Modified-Since the
     date stored by the last successful run (build_info 'source_files_<year>').
     An unchanged table answers 304 with no content; a table that comes back
     is compared by sha256.
  2. Nothing changed: stop. No database writes, no club directory download.
  3. Something changed: download each changed table's other-gender twin too
     (an age group's national ranks are rewritten from its men's and women's
     table together), the club directory, then
     build_db --year Y --files <those tables> (new results + national ranks,
     only the values that changed), the rank history, and the new
     fingerprint. (International ranks, ~3 h of worldathletics.org
     requests, are switched off for now: INTERNATIONAL_RANKS below.)

The fingerprint is stored only after every step has succeeded, so a run
that fails halfway is simply redone the next time.

--initial: every season's tables and the club directory, build_db --fresh,
the rank history of every season, and every season's fingerprint. It wipes
the database, so it refuses to run on one that has data unless --yes is
given. For production build locally and use tools/push_production.py
instead: building straight against the remote database takes hours.

Options: --force (current year / --year: download and load every table even
if nothing changed), --check-only (only report what changed, write nothing).
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

from app import db
from pipeline import downloader
from pipeline.build_db import PROD_SCHEMA, season_files
from pipeline.parse_tables import FILENAME_RE

# World/Europe ranks are off until the national ranks are fully debugged
# (they're hidden on the site too: app/api.py INTERNATIONAL_RANKS). Set to
# True to run `wa_ranking --scope international` again after the national one.
INTERNATIONAL_RANKS = False

FINGERPRINT_KEY = 'source_files_{}'   # per season: {file: {sha256, last_modified}}
LEGACY_FINGERPRINT_KEY = 'source_hashes'  # before 2026-12: current season, {file: sha256}


def stored_fingerprint(year):
    """The fingerprint the last successful run saved for `year`, or {}."""
    conn = db.connect(PROD_SCHEMA)
    try:
        if not conn.table_exists('build_info'):
            return {}
        row = conn.execute('SELECT value FROM build_info WHERE key = ?',
                           (FINGERPRINT_KEY.format(year),)).fetchone()
        if row:
            return json.loads(row[0])
        if year == downloader.CURRENT_YEAR:
            row = conn.execute('SELECT value FROM build_info WHERE key = ?',
                               (LEGACY_FINGERPRINT_KEY,)).fetchone()
            if row:
                return {name: {'sha256': sha} for name, sha in json.loads(row[0]).items()}
        return {}
    finally:
        conn.close()


def save_fingerprint(year, files):
    conn = db.connect(PROD_SCHEMA)
    try:
        conn.execute(
            'INSERT INTO build_info(key, value) VALUES (?, ?) '
            'ON CONFLICT (key) DO UPDATE SET value = excluded.value',
            (FINGERPRINT_KEY.format(year), json.dumps(files, sort_keys=True)),
        )
        conn.commit()
    finally:
        conn.close()


def database_has_data():
    conn = db.connect(PROD_SCHEMA)
    try:
        return conn.table_exists('season') and conn.execute(
            'SELECT 1 FROM season LIMIT 1').fetchone() is not None
    finally:
        conn.close()


def twin(name, names):
    """The other-gender table of the same age group, season and
    indoor/outdoor ("ssm26.html" -> "ssw26.html"), if has.hr has one."""
    m = FILENAME_RE.match(name)
    if not m:
        return None
    for other in names:
        o = FILENAME_RE.match(other)
        if (o and other != name and o.group(1).lower() == m.group(1).lower()
                and o.group(3) == m.group(3) and bool(o.group(4)) == bool(m.group(4))):
            return other
    return None


def run_step(*args):
    """Runs `python -m <args>` and stops the whole update if it fails."""
    print(f"\n=== python -m {' '.join(args)}", flush=True)
    subprocess.run([sys.executable, '-m', *args], check=True)


def rank_history(year):
    run_step('pipeline.wa_ranking', '--scope', 'national', '--season', str(year))
    if INTERNATIONAL_RANKS:
        run_step('pipeline.wa_ranking', '--scope', 'international', '--season', str(year))


def update_season(year, force=False, check_only=False):
    """Current year / --year mode (see module docstring)."""
    known = stored_fingerprint(year)
    print(f"Season {year}: asking has.hr for changes since the last run"
          f"{'' if known else ' (none stored: every table counts as new)'}.", flush=True)
    files, changed, saved = downloader.fetch_season(year, known, conditional=not force)
    if not files:
        if year == downloader.CURRENT_YEAR and not known:
            print(f"has.hr has no {year} tables yet: nothing to do.")
            return
        raise SystemExit(f"no {year} season tables fetched -- has.hr down or the page changed?")
    gone = sorted(known.keys() - files.keys())

    print(f"\n{len(changed)} of {len(files)} season-table files changed since the last run:")
    for name in sorted(changed):
        print(f"  {'+' if name not in known else '~'} {name}")
    for name in gone:
        print(f"  - {name} (no longer on has.hr; its results stay)")

    if check_only:
        return
    if not changed and not force:
        print("Nothing new on has.hr: skipping the build and the rankings.")
        if any(files[n] != known.get(n) for n in files):
            # Same content, but new Last-Modified dates learned: keep them,
            # so next time these tables cost a 304 instead of a download.
            save_fingerprint(year, {**known, **files})
            print("Saved the tables' Last-Modified dates for next time.")
        return

    load = set(files) if force else set(changed)
    load |= {t for t in (twin(n, files) for n in list(load)) if t}
    missing = sorted(load - saved)
    if missing:
        print(f"\nDownloading the twins of the changed tables: {', '.join(missing)}")
        more, _, more_saved = downloader.fetch_season(year, known, names=missing, conditional=False)
        files.update(more)
        saved |= more_saved
        lost = sorted(set(missing) - more_saved)
        if lost:
            raise SystemExit(f"couldn't download {', '.join(lost)} -- try again later")
    downloader.download_clubs()

    run_step('pipeline.build_db', '--year', str(year), '--files', *sorted(load))
    rank_history(year)
    save_fingerprint(year, files)
    print(f"\nDone; {year} fingerprint saved.")


def initial(yes=False):
    """--initial mode (see module docstring)."""
    if database_has_data() and not yes:
        raise SystemExit(f"{db.describe(PROD_SCHEMA)} already has data and --initial wipes it; "
                         "pass --yes to really rebuild it from scratch")
    downloader.download_all()
    downloader.download_clubs()
    run_step('pipeline.build_db', '--fresh')
    data_dir = Path(downloader.OUTPUT_DIR)
    years = sorted(int(p.name) for p in data_dir.iterdir() if p.is_dir() and p.name.isdigit())
    for year in years:
        rank_history(year)
    # Fingerprints from the files on disk. No Last-Modified dates yet, so the
    # first normal run downloads the current season once in full to learn them.
    for year in years:
        save_fingerprint(year, {
            p.name: {'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
            for p in season_files(data_dir / str(year))})
    print(f"\nDone; {len(years)} seasons built and fingerprinted.")


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--year', type=int,
                      help='update this season instead of the current one')
    mode.add_argument('--initial', action='store_true',
                      help='set up the database from scratch: every season (wipes it)')
    parser.add_argument('--yes', action='store_true',
                        help='with --initial: really wipe a database that has data')
    parser.add_argument('--force', action='store_true',
                        help="download and load every table even if has.hr hasn't changed")
    parser.add_argument('--check-only', action='store_true',
                        help='only report which tables changed; write nothing')
    args = parser.parse_args()
    if args.initial and (args.force or args.check_only):
        parser.error('--force and --check-only are for the current-year / --year modes')
    if args.yes and not args.initial:
        parser.error('--yes only goes with --initial')

    print(f"Target: {db.describe(PROD_SCHEMA)}", flush=True)
    if args.initial:
        initial(yes=args.yes)
    else:
        update_season(args.year or downloader.CURRENT_YEAR, force=args.force,
                      check_only=args.check_only)


if __name__ == '__main__':
    main()
