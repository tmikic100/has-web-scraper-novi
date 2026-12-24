"""Local test Postgres (docker-compose.yml, service "db") -- the same engine
Railway runs, so Postgres-only behaviour (DATE columns coming back as
datetime.date, locking, types) shows up before a change reaches production.

    docker compose up -d db
    py -m tools.local_pg load      # copy data/athletics.db into it
    py -m tools.local_pg status    # row counts + data version
    py -m tools.local_pg url       # the DATABASE_URL to point tools at it

To start from exactly what's live: pull production into SQLite first
(`railway run --service Postgres py -m tools.pull_production`), then load.

Only ever talks to localhost: refuses any other host, so it can't be pointed
at production by accident.
"""
import argparse
import os
import sqlite3
from urllib.parse import urlparse

import psycopg2
import psycopg2.extras

from app import db
from tools.push_production import TABLES, push

LOCAL_DSN = os.environ.get('LOCAL_DATABASE_URL', 'postgresql://hws:hws@localhost:5433/hws')


def local_dsn():
    host = urlparse(LOCAL_DSN).hostname
    if host not in ('localhost', '127.0.0.1', '::1'):
        raise SystemExit(f'local_pg only targets localhost, not {host!r}')
    return LOCAL_DSN


def copy_ranking_cache(dsn):
    """The WA ranking cache isn't a build table, so push() leaves it alone.
    Copy it too when the local SQLite has it (pull_production brings it
    along), so wa_ranking runs locally without re-scraping everything."""
    local = sqlite3.connect(db.sqlite_path(db.DEFAULT_SCHEMA))
    if not local.execute("SELECT 1 FROM sqlite_master WHERE name = 'wa_ranking_cache'").fetchone():
        return
    rows = local.execute('SELECT key, value FROM wa_ranking_cache').fetchall()
    pg = psycopg2.connect(dsn)
    cur = pg.cursor()
    cur.execute('CREATE TABLE IF NOT EXISTS wa_ranking_cache (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
    cur.execute('TRUNCATE wa_ranking_cache')
    psycopg2.extras.execute_values(cur, 'INSERT INTO wa_ranking_cache (key, value) VALUES %s',
                                   rows, page_size=5000)
    pg.commit()
    pg.close()
    print(f'wa_ranking_cache: {len(rows)}')


def status(dsn):
    pg = psycopg2.connect(dsn)
    cur = pg.cursor()
    for table in TABLES + ['wa_ranking_cache']:
        cur.execute('SELECT to_regclass(%s)', (f'public."{table}"',))
        if cur.fetchone()[0] is None:
            print(f'{table}: (missing)')
            continue
        cur.execute(f'SELECT COUNT(*) FROM public."{table}"')
        print(f'{table}: {cur.fetchone()[0]}')
    cur.execute("SELECT to_regclass('public.build_info')")
    if cur.fetchone()[0] is not None:
        cur.execute("SELECT value FROM build_info WHERE key = 'data_version'")
        print('data version:', (cur.fetchone() or ['?'])[0])
    pg.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('command', choices=['load', 'status', 'url'])
    args = parser.parse_args()
    dsn = local_dsn()
    if args.command == 'url':
        print(dsn)
    elif args.command == 'load':
        push(dsn, label='local Postgres')
        copy_ranking_cache(dsn)
    else:
        status(dsn)


if __name__ == '__main__':
    main()
