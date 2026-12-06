"""
Database connections for everything (API, pipeline, tools). The backend is
picked by the DATABASE_URL env var:

  - set to a postgres:// URL (Railway, GitHub Actions) -> Postgres. A
    "schema" is a real Postgres schema, selected with SET search_path.
  - unset (local development) -> SQLite files in data/: athletics.db for the
    "public" schema, athletics_<schema>.db for any other (e.g.
    athletics_test_build.db for `build_db --test`).

Every query in this codebase is written once, sqlite3-style ('?'
placeholders, conn.execute(...)), and both wrappers below accept it:
  - PgConnection translates '?' to psycopg2's '%s', and batches bulk
    INSERTs through execute_values.
  - SqliteConnection translates the few Postgres-only bits of DDL in
    build_db.py's SCHEMA_SQL/ENSURE_SQL (SERIAL, ADD COLUMN IF NOT EXISTS).

dict_rows=True makes rows plain dicts (row['col'], dict(row), row.get())
on both backends; dict_rows=False gives plain tuples.
"""
import os
import re
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SCHEMA = 'public'


def is_postgres():
    return os.environ.get('DATABASE_URL', '').startswith(('postgres://', 'postgresql://'))


def sqlite_path(schema):
    if schema == DEFAULT_SCHEMA:
        return BASE_DIR / 'data' / 'athletics.db'
    return BASE_DIR / 'data' / f'athletics_{schema}.db'


def describe(schema=DEFAULT_SCHEMA):
    """Human-readable target, for log lines -- never includes credentials."""
    if is_postgres():
        return f'postgres schema "{schema}"'
    return f'sqlite {sqlite_path(schema).name}'


# ---------------------------------------------------------------------------
# Postgres
# ---------------------------------------------------------------------------

# A single-row "VALUES (%s, %s, ...)" clause. executemany() swaps it for
# "VALUES %s" so execute_values sends rows in batches of 1000 instead of one
# round trip per row (seconds instead of minutes over the network). UPDATEs
# have no VALUES clause and fall through to plain executemany.
_VALUES_PLACEHOLDER_RE = re.compile(r'VALUES\s*\(\s*%s(?:\s*,\s*%s)*\s*\)', re.IGNORECASE)


class PgConnection:
    def __init__(self, pg_conn, dict_rows=False):
        import psycopg2.extras
        self._extras = psycopg2.extras
        self._conn = pg_conn
        self._cursor_factory = psycopg2.extras.RealDictCursor if dict_rows else None

    def execute(self, sql, params=()):
        cur = self._conn.cursor(cursor_factory=self._cursor_factory)
        cur.execute(sql.replace('?', '%s'), params)
        return cur

    def executemany(self, sql, seq_of_params):
        seq_of_params = list(seq_of_params)
        translated = sql.replace('?', '%s')
        cur = self._conn.cursor(cursor_factory=self._cursor_factory)
        match = _VALUES_PLACEHOLDER_RE.search(translated)
        if match and seq_of_params:
            bulk_sql = translated[:match.start()] + 'VALUES %s' + translated[match.end():]
            self._extras.execute_values(cur, bulk_sql, seq_of_params, page_size=1000)
        else:
            cur.executemany(translated, seq_of_params)
        return cur

    def executescript(self, sql):
        # psycopg2 has no executescript, but a multi-statement string through
        # a plain unparameterized execute() works the same.
        cur = self._conn.cursor()
        cur.execute(sql)
        return cur

    def table_exists(self, name):
        return self.execute(
            'SELECT 1 FROM information_schema.tables '
            'WHERE table_schema = current_schema() AND table_name = ?',
            (name,),
        ).fetchone() is not None

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


# ---------------------------------------------------------------------------
# SQLite
# ---------------------------------------------------------------------------

_ADD_COLUMN_IF_NOT_EXISTS_RE = re.compile(
    r'ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\s+(\w+)\s+([^;]*);',
    re.IGNORECASE,
)


def _dict_factory(cursor, row):
    return {col[0]: row[i] for i, col in enumerate(cursor.description)}


class SqliteConnection:
    def __init__(self, sqlite_conn, dict_rows=False):
        self._conn = sqlite_conn
        if dict_rows:
            self._conn.row_factory = _dict_factory

    def execute(self, sql, params=()):
        return self._conn.execute(sql, params)

    def executemany(self, sql, seq_of_params):
        return self._conn.executemany(sql, seq_of_params)

    def executescript(self, sql):
        sql = re.sub(r'\bSERIAL\s+PRIMARY\s+KEY\b', 'INTEGER PRIMARY KEY', sql, flags=re.IGNORECASE)
        # SQLite has no ADD COLUMN IF NOT EXISTS -- check the column list
        # ourselves and run a plain ADD COLUMN only when it's missing.
        for table, column, definition in _ADD_COLUMN_IF_NOT_EXISTS_RE.findall(sql):
            existing = {r[1] for r in self._conn.execute(f'PRAGMA table_info("{table}")')}
            if column not in existing:
                self._conn.execute(f'ALTER TABLE "{table}" ADD COLUMN {column} {definition}')
        sql = _ADD_COLUMN_IF_NOT_EXISTS_RE.sub('', sql)
        return self._conn.executescript(sql)

    def table_exists(self, name):
        return self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        ).fetchone() is not None

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


# ---------------------------------------------------------------------------

def prepare(schema=DEFAULT_SCHEMA, fresh=False):
    """Makes sure `schema` exists before a build writes into it; with
    fresh=True, wipes it first (Postgres: DROP SCHEMA ... CASCADE; SQLite:
    delete the file)."""
    if is_postgres():
        import psycopg2
        pg_conn = psycopg2.connect(os.environ['DATABASE_URL'])
        try:
            cur = pg_conn.cursor()
            if fresh:
                cur.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')
            pg_conn.commit()
        finally:
            pg_conn.close()
    elif fresh:
        sqlite_path(schema).unlink(missing_ok=True)


def connect(schema=DEFAULT_SCHEMA, dict_rows=False):
    """Opens a connection scoped to `schema` on whichever backend
    DATABASE_URL selects (see module docstring)."""
    if is_postgres():
        import psycopg2
        conn = PgConnection(psycopg2.connect(os.environ['DATABASE_URL']), dict_rows=dict_rows)
        conn.execute(f'SET search_path TO "{schema}"')
        return conn
    return SqliteConnection(sqlite3.connect(sqlite_path(schema)), dict_rows=dict_rows)
