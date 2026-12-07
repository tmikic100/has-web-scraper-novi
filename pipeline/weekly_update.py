"""The weekly update in one command, used by GitHub Actions and by the
Railway cron service `weekly-update` (Dockerfile.pipeline).

  1. Download this season's tables and the club directory from has.hr.
  2. Fingerprint the season tables (sha256 per file) and compare with the
     fingerprint the last successful run stored in the database
     (build_info 'source_hashes').
  3. Nothing changed: stop. No database writes, no rankings, no
     worldathletics.org requests.
  4. Something changed: build_db --current-season, the national ranking, the
     international ranking (~3 h of worldathletics.org requests), then store
     the new fingerprint.

The fingerprint is stored only after every step has succeeded, so a run
that fails halfway is simply redone the next week.

The club directory isn't part of the fingerprint: a new club only matters
once its athletes have results, and those change the season tables anyway.

Run: python -m pipeline.weekly_update               normal weekly run
     python -m pipeline.weekly_update --force       run every step even if
                                                    has.hr hasn't changed
     python -m pipeline.weekly_update --check-only  only report whether
                                                    anything changed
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

FINGERPRINT_KEY = 'source_hashes'


def fingerprint(year):
    """{file name: sha256} for one season's downloaded tables."""
    year_dir = Path(downloader.OUTPUT_DIR) / str(year)
    if not year_dir.is_dir():
        return {}
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in season_files(year_dir)}


def stored_fingerprint():
    """The fingerprint saved by the last successful run, or {} if none."""
    conn = db.connect(PROD_SCHEMA)
    try:
        if not conn.table_exists('build_info'):
            return {}
        row = conn.execute('SELECT value FROM build_info WHERE key = ?', (FINGERPRINT_KEY,)).fetchone()
        return json.loads(row[0]) if row else {}
    finally:
        conn.close()


def save_fingerprint(hashes):
    conn = db.connect(PROD_SCHEMA)
    try:
        # build_db creates this table too; repeated so an old database works.
        conn.execute('CREATE TABLE IF NOT EXISTS build_info (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        conn.execute(
            'INSERT INTO build_info(key, value) VALUES (?, ?) '
            'ON CONFLICT (key) DO UPDATE SET value = excluded.value',
            (FINGERPRINT_KEY, json.dumps(hashes, sort_keys=True)),
        )
        conn.commit()
    finally:
        conn.close()


def describe_changes(old, new):
    """Lines like '+ ssm26.html' (new file), '~ ssm26d.html' (changed),
    '- x.html' (gone)."""
    lines = [f"+ {n}" for n in sorted(new.keys() - old.keys())]
    lines += [f"~ {n}" for n in sorted(new.keys() & old.keys()) if new[n] != old[n]]
    lines += [f"- {n}" for n in sorted(old.keys() - new.keys())]
    return lines


def run_step(*args):
    """Runs `python -m <args>` and stops the whole update if it fails."""
    print(f"\n=== python -m {' '.join(args)}", flush=True)
    subprocess.run([sys.executable, '-m', *args], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--force', action='store_true',
                        help="run every step even if has.hr's tables haven't changed")
    parser.add_argument('--check-only', action='store_true',
                        help='download and report changes, but write nothing')
    args = parser.parse_args()

    year = downloader.CURRENT_YEAR
    print(f"Target: {db.describe(PROD_SCHEMA)}", flush=True)
    downloader.download_all(current_season_only=True)
    downloader.download_clubs()

    new = fingerprint(year)
    if not new:
        raise SystemExit(f"no {year} season tables downloaded -- has.hr down or the page changed?")
    changes = describe_changes(stored_fingerprint(), new)

    print(f"\n{len(changes)} of {len(new)} season-table files changed since the last run:")
    for line in changes:
        print(f"  {line}")

    if args.check_only:
        return
    if not changes and not args.force:
        print("Nothing new on has.hr: skipping the build and the rankings.")
        return

    run_step('pipeline.build_db', '--current-season')
    run_step('pipeline.wa_ranking', '--scope', 'national')
    run_step('pipeline.wa_ranking', '--scope', 'international')
    save_fingerprint(new)
    print("\nDone; fingerprint saved.")


if __name__ == '__main__':
    main()
