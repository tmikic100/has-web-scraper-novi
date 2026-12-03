"""
Shared Postgres connection helper for the whole pipeline (build_db.py,
wa_ranking.py, api.py) -- all three used to open their own sqlite3
connection directly; now they all go through connect() here instead,
pointed at Railway's Postgres via the DATABASE_URL environment variable.

This wraps psycopg2 so the rest of the codebase could keep its sqlite3-era
call shape almost unchanged:
  - conn.execute(sql, params) as a shorthand for cursor()+execute(), the way
    sqlite3.Connection supports directly and psycopg2.connection doesn't.
  - '?' placeholders, translated to psycopg2's '%s' here -- every query in
    this codebase was written for sqlite3's placeholder style.
  - conn.executemany(...) / conn.executescript(...), matching sqlite3's own
    methods (psycopg2 has executemany but not executescript; a multi-
    statement string works fine through a plain .execute() call instead,
    confirmed against the real Railway Postgres instance).

dict_rows=True makes execute()/cursor() return psycopg2.extras.RealDictRow
rows (dict-like: row['col'], dict(row)) instead of plain tuples -- api.py
and wa_ranking.py both relied on sqlite3.Row for that; build_db.py never set
a row_factory at all, so it gets plain tuples (dict_rows=False, the
default) to match its positional `for a, b, c in conn.execute(...)` style
unchanged.
"""
import os
import re

import psycopg2
import psycopg2.extras

# Matches a single-row "VALUES (?, ?, ...)" clause (post '?'->'%s'
# translation, so written here against %s) in an INSERT statement --
# everything executemany() below is ever called with in this codebase.
# Swapping this for Postgres' own "VALUES %s" bulk form is what lets
# psycopg2.extras.execute_values batch hundreds/thousands of rows into a
# handful of network round trips instead of one per row -- the difference
# between build_db.py's wapoint population (up to ~1400 rows per
# discipline, ~300 disciplines in a real --fresh build) taking seconds vs.
# taking so long over a network connection it looks hung. UPDATE statements
# (wa_ranking.py's other executemany calls) have no VALUES clause at all,
# so they never match this and fall through to plain per-row executemany,
# which is fine at their much smaller row counts.
_VALUES_PLACEHOLDER_RE = re.compile(r'VALUES\s*\(\s*%s(?:\s*,\s*%s)*\s*\)', re.IGNORECASE)


class Connection:
    def __init__(self, pg_conn, dict_rows=False):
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
            # A bulk INSERT ... VALUES (one row's worth of placeholders) --
            # rewrite to Postgres' "VALUES %s" form and let execute_values
            # batch every row into a handful of round trips instead of one
            # per row (see _VALUES_PLACEHOLDER_RE above for why).
            bulk_sql = translated[:match.start()] + 'VALUES %s' + translated[match.end():]
            psycopg2.extras.execute_values(cur, bulk_sql, seq_of_params, page_size=1000)
        else:
            cur.executemany(translated, seq_of_params)
        return cur

    def executescript(self, sql):
        """Runs a multi-statement, semicolon-separated SQL string in one
        call, the way sqlite3's executescript() does -- used for schema
        DDL. psycopg2 has no equivalent method, but a plain, unparameterized
        .execute() on a multi-statement string works identically (confirmed
        against Railway's actual Postgres instance, not just assumed)."""
        cur = self._conn.cursor()
        cur.execute(sql)
        return cur

    def cursor(self, **kwargs):
        kwargs.setdefault('cursor_factory', self._cursor_factory)
        return self._conn.cursor(**kwargs)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def connect(dsn=None, dict_rows=False):
    """Opens a new Postgres connection, wrapped for sqlite3-style ergonomics
    (see Connection above). dsn defaults to the DATABASE_URL environment
    variable Railway injects into every service in the project."""
    pg_conn = psycopg2.connect(dsn or os.environ['DATABASE_URL'])
    return Connection(pg_conn, dict_rows=dict_rows)
