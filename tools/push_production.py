"""Replaces production's data with the local data/athletics.db -- the fast way
to do a `build_db --fresh` on production (building straight against the
remote database takes hours: several round trips per result line).

    python -m pipeline.build_db --fresh                       # build locally
    python -m tools.check_records                             # check it
    railway run --service Postgres py -m tools.push_production --staging-only   # trial
    railway run --service Postgres py -m tools.push_production --yes

How: every table is created and filled in a separate "push_staging" schema,
then swapped into "public" in one short transaction, so the site serves the
old data until the swap and a failure part-way changes nothing in public.

Kept from production: wa_ranking_cache (slow to scrape again) and each club's
is_public setting. Back up production first (tools/pull_production.py).
Connection: same as pull_production (Railway variables or PROD_DATABASE_URL).
"""
import argparse
import sqlite3

import psycopg2
import psycopg2.extras

from app import db
from pipeline.build_db import ENSURE_SQL, SCHEMA_SQL
from tools.pull_production import production_dsn

STAGING = 'push_staging'
# The tables a build writes, in foreign-key order.
TABLES = ['season', 'club', 'athlete', 'athlete_alias', 'clubathlete', 'discipline',
          'wapoint', 'race', 'raceathlete', 'rank_snapshot', 'build_info']
BOOLEAN_COLUMNS = {('club', 'is_public')}  # SQLite stores these as 0/1


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--yes', action='store_true', help='really replace production data')
    parser.add_argument('--staging-only', action='store_true',
                        help='trial: fill and check the staging schema, then drop it; public is untouched')
    args = parser.parse_args()
    if not (args.yes or args.staging_only):
        parser.error('this replaces production data; pass --yes (or --staging-only for a trial)')
    push(production_dsn(), staging_only=args.staging_only)


def push(dsn, staging_only=False, label='production'):
    """Replaces the build tables in `dsn`'s public schema with local
    data/athletics.db (see module docstring). tools/local_pg.py reuses this
    for the local test Postgres."""
    local = sqlite3.connect(db.sqlite_path(db.DEFAULT_SCHEMA))
    pg = psycopg2.connect(dsn)
    cur = pg.cursor()

    # 1. Staging schema with the current schema definition, filled from local.
    cur.execute(f'DROP SCHEMA IF EXISTS {STAGING} CASCADE')
    cur.execute(f'CREATE SCHEMA {STAGING}')
    cur.execute(f'SET search_path TO {STAGING}')
    cur.execute(SCHEMA_SQL)
    cur.execute(ENSURE_SQL)
    for table in TABLES:
        cur.execute('SELECT column_name FROM information_schema.columns '
                    'WHERE table_schema = %s AND table_name = %s', (STAGING, table))
        pg_cols = {c for (c,) in cur.fetchall()}
        cols = [r[1] for r in local.execute(f'PRAGMA table_info("{table}")') if r[1] in pg_cols]
        rows = local.execute(f'SELECT {", ".join(cols)} FROM "{table}"').fetchall()
        bools = [i for i, c in enumerate(cols) if (table, c) in BOOLEAN_COLUMNS]
        if bools:
            rows = [tuple(bool(v) if i in bools and v is not None else v for i, v in enumerate(r))
                    for r in rows]
        psycopg2.extras.execute_values(
            cur, f'INSERT INTO {STAGING}."{table}" ({", ".join(cols)}) VALUES %s', rows, page_size=5000)
        if 'id' in cols:
            cur.execute(f"SELECT setval(pg_get_serial_sequence('{STAGING}.\"{table}\"', 'id'), "
                        f"COALESCE((SELECT MAX(id) FROM {STAGING}.\"{table}\"), 1))")
        cur.execute(f'SELECT COUNT(*) FROM {STAGING}."{table}"')
        staged = cur.fetchone()[0]
        if staged != len(rows):
            raise SystemExit(f'{table}: staged {staged} rows, expected {len(rows)} -- nothing swapped')
        print(f'{table}: {len(rows)}', flush=True)

    # Keep production's club visibility choices (if it has the column yet).
    cur.execute("SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' "
                "AND table_name = 'club' AND column_name = 'is_public'")
    if cur.fetchone():
        cur.execute(f"""
            UPDATE {STAGING}.club s SET is_public = p.is_public
            FROM public.club p WHERE p.short_name = s.short_name
        """)
    pg.commit()

    if staging_only:
        cur.execute(f'DROP SCHEMA {STAGING} CASCADE')
        pg.commit()
        print('staging-only: everything staged fine; dropped it again, public untouched')
        return

    # 2. Swap: drop public's build tables, move the staging ones in.
    cur.execute('SET search_path TO public')
    for table in reversed(TABLES):
        cur.execute(f'DROP TABLE IF EXISTS public."{table}" CASCADE')
    for table in TABLES:
        cur.execute(f'ALTER TABLE {STAGING}."{table}" SET SCHEMA public')
    cur.execute(f'DROP SCHEMA {STAGING} CASCADE')
    pg.commit()

    # 3. Planner statistics (see build_db.build).
    pg.autocommit = True
    cur.execute('ANALYZE')
    cur.execute("SELECT value FROM build_info WHERE key = 'data_version'")
    print(f'{label} now at data version', (cur.fetchone() or ['?'])[0])
    pg.close()
    local.close()


if __name__ == '__main__':
    main()
