"""Copies the production Postgres "public" schema into the local SQLite
data/athletics.db, so local testing runs against exactly what's live. Read-only
on the production side.

Run through the Railway CLI with the Postgres service, which injects its
connection variables without them ever being printed:
  railway run --service Postgres py -m tools.pull_production

Or pass a public connection string explicitly via PROD_DATABASE_URL.
(Deliberately not DATABASE_URL -- that would switch db.py itself onto
Postgres.)
"""
import datetime
import decimal
import os
import sqlite3

import psycopg2

from app import db
from pipeline.build_db import ENSURE_SQL, SCHEMA_SQL

CACHE_TABLE_SQL = 'CREATE TABLE IF NOT EXISTS wa_ranking_cache (key TEXT PRIMARY KEY, value TEXT NOT NULL);'


def production_dsn():
    if os.environ.get('PROD_DATABASE_URL'):
        return os.environ['PROD_DATABASE_URL']
    # The service's own DATABASE_URL points at postgres.railway.internal,
    # which only resolves inside Railway -- go through the public TCP proxy.
    return (
        f"postgresql://{os.environ['PGUSER']}:{os.environ['PGPASSWORD']}"
        f"@{os.environ['RAILWAY_TCP_PROXY_DOMAIN']}:{os.environ['RAILWAY_TCP_PROXY_PORT']}"
        f"/{os.environ['PGDATABASE']}"
    )


def to_sqlite(value):
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    return value


def main():
    pg = psycopg2.connect(production_dsn())
    pg.set_session(readonly=True)

    target = db.sqlite_path(db.DEFAULT_SCHEMA)
    tmp = target.with_suffix('.db.pulling')
    tmp.unlink(missing_ok=True)
    local = db.SqliteConnection(sqlite3.connect(tmp))
    local.executescript(SCHEMA_SQL)
    local.executescript(ENSURE_SQL)
    local.executescript(CACHE_TABLE_SQL)

    meta = pg.cursor()
    meta.execute("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name
    """)
    for (table,) in meta.fetchall():
        if not local.table_exists(table):
            print(f'{table}: skipped (not in local schema)')
            continue
        local_cols = {r[1] for r in local.execute(f'PRAGMA table_info("{table}")')}
        meta.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position",
            (table,),
        )
        cols = [c for (c,) in meta.fetchall() if c in local_cols]
        col_list = ', '.join(f'"{c}"' for c in cols)
        insert = f'INSERT INTO "{table}" ({col_list}) VALUES ({", ".join("?" for _ in cols)})'

        rows_cur = pg.cursor(name=f'pull_{table}')  # server-side, streams in batches
        rows_cur.itersize = 5000
        rows_cur.execute(f'SELECT {col_list} FROM public."{table}"')
        count = 0
        while batch := rows_cur.fetchmany(5000):
            local.executemany(insert, ([to_sqlite(v) for v in row] for row in batch))
            count += len(batch)
        rows_cur.close()
        print(f'{table}: {count}')

    local.commit()
    local.execute('ANALYZE')  # planner statistics; see build_db.build
    local.commit()
    local.close()
    pg.close()
    tmp.replace(target)
    print(f'-> {target.name}')


if __name__ == '__main__':
    main()
