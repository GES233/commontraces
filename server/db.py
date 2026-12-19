"""A thin database layer: SQLite for local use, Postgres (e.g. Supabase) in production.

Queries are written once with `?` placeholders. Set DATABASE_URL to a
postgres:// URL to use Postgres; anything else is a SQLite file path.
"""
from __future__ import annotations

import os
import sqlite3
import threading
from pathlib import Path

SCHEMA_DIR = Path(__file__).parent / "schema"


class Row(dict):
    """Rows behave like sqlite3.Row on both backends: r["name"], r.name in templates, r[0]."""

    def __getitem__(self, k):
        if isinstance(k, int):
            return list(self.values())[k]
        return super().__getitem__(k)


class Cursor:
    def __init__(self, rows, rowcount):
        self._rows, self.rowcount = rows, rowcount

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return self._rows

    def __iter__(self):
        return iter(self._rows)


class DB:
    def __init__(self, url: str):
        self.url = url
        self.pg = url.startswith(("postgres://", "postgresql://"))
        self._local = threading.local()
        if self.pg:
            import psycopg  # noqa: F401  (optional dependency)

    def _conn(self):
        c = getattr(self._local, "conn", None)
        if c is not None and self.pg and c.closed:
            c = None
        if c is None:
            if self.pg:
                import psycopg
                from psycopg.rows import dict_row
                c = psycopg.connect(self.url, row_factory=dict_row, prepare_threshold=None)
            else:
                Path(self.url).parent.mkdir(parents=True, exist_ok=True)
                c = sqlite3.connect(self.url, check_same_thread=False)
                c.row_factory = lambda cur, row: Row(zip([d[0] for d in cur.description], row))
                c.execute("pragma journal_mode=wal")
            self._local.conn = c
        return c

    def __call__(self):
        return Tx(self)

    def init(self):
        sql = (SCHEMA_DIR / ("postgres.sql" if self.pg else "sqlite.sql")).read_text()
        with self() as c:
            if self.pg:
                c.raw.execute(sql)
            else:
                c.raw.executescript(sql)
            # Databases made by older versions: add columns that came later.
            for col in MIGRATE_USERS:
                if self.pg:
                    c.raw.execute(f"alter table users add column if not exists {col} integer default 0")
                elif col not in {r[1] for r in c.raw.execute("pragma table_info(users)")}:
                    c.raw.execute(f"alter table users add column {col} integer default 0")


MIGRATE_USERS = ("show_stats", "show_traces")


class Tx:
    """`with db() as c:` gives one transaction; commits on success, rolls back on error."""

    def __init__(self, db: DB):
        self.db = db

    def __enter__(self):
        self.raw = self.db._conn()
        return self

    def __exit__(self, et, ev, tb):
        if et is None:
            self.raw.commit()
        else:
            self.raw.rollback()
        return False

    def execute(self, sql: str, params=()) -> Cursor:
        if self.db.pg:
            cur = self.raw.execute(sql.replace("?", "%s"), params)
            rows = [Row(r) for r in cur.fetchall()] if cur.description else []
        else:
            cur = self.raw.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
        return Cursor(rows, cur.rowcount)


def from_env(default_path: str) -> DB:
    return DB(os.environ.get("DATABASE_URL") or default_path)
