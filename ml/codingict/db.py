"""One small adapter so the same SQL runs on SQLite (local dev, tests) or PostgreSQL (production).

Set DATABASE_URL (for example Render's internal Postgres URL) and CodingICT keeps encounters, the
audit log, sign-in approvals and the LangGraph checkpoints (paused review threads) in Postgres, under
its own schema (CODINGICT_DB_SCHEMA, default "codingict") so it can share an existing database.
Without DATABASE_URL it uses SQLite files under the artifacts directory, as before.

Models, flows and coder-feedback files stay on the artifacts disk: they are files the training jobs
read directly.

SQL is written once, SQLite style: '?' parameters and standard ON CONFLICT upserts; this module
translates the parameters for psycopg.
"""

from __future__ import annotations

import atexit
import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

_SCHEMA_OK = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def database_url() -> str | None:
    url = (os.environ.get("DATABASE_URL") or "").strip()
    return url or None


def db_schema() -> str:
    s = (os.environ.get("CODINGICT_DB_SCHEMA") or "codingict").strip().lower()
    if not _SCHEMA_OK.match(s):
        raise ValueError(f"CODINGICT_DB_SCHEMA must be a plain identifier, got {s!r}")
    return s


class _Rows:
    def __init__(self, rows: list[tuple]):
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class DB:
    """execute(sql, params) -> rows with fetchone/fetchall; commit() is a no-op on Postgres (autocommit)."""

    def __init__(self, sqlite_path: Path, url: str | None = None, schema: str | None = None):
        self.url = url if url is not None else database_url()
        self._lock = threading.RLock()
        if self.url:
            self.kind = "postgres"
            self.schema = schema or db_schema()
            self.pool = postgres_pool(self.url, self.schema)
            self.conn = None
        else:
            self.kind = "sqlite"
            self.schema = None
            self.path = Path(sqlite_path)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = self._sqlite()

    def _sqlite(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")  # this connection and the checkpointer's don't block each other's reads
        return conn

    def execute(self, sql: str, params: Any = ()) -> _Rows:
        if self.kind == "sqlite":
            with self._lock:  # one statement at a time on this connection, committed before the lock is released
                rows = self.conn.execute(sql, tuple(params)).fetchall()
                self.conn.commit()
                return _Rows(rows)
        with self.pool.connection() as conn:
            cur = conn.execute(sql.replace("?", "%s"), tuple(params))
            return _Rows(cur.fetchall() if cur.description else [])

    def commit(self) -> None:
        if self.kind == "sqlite":
            with self._lock:
                self.conn.commit()

    def checkpointer(self):
        """LangGraph saver on the same database: paused review threads survive restarts and redeploys."""
        if self.kind == "sqlite":
            from langgraph.checkpoint.sqlite import SqliteSaver
            # Its own connection: SqliteSaver locks only its own statements, so on a shared connection a flow's
            # checkpoint writes interleave with another request thread's index writes and SQLite raises
            # "cannot start a transaction within a transaction".
            return SqliteSaver(self._sqlite())
        from langgraph.checkpoint.postgres import PostgresSaver
        saver = PostgresSaver(postgres_pool(self.url, self.schema, dict_rows=True))
        saver.setup()
        return saver


_POOLS: dict[tuple, Any] = {}
_POOL_LOCK = threading.Lock()


def postgres_pool(url: str, schema: str, dict_rows: bool = False):
    """A small shared pool per (url, schema, row type). Dead connections are replaced on checkout."""
    key = (url, schema, dict_rows)
    with _POOL_LOCK:
        if key in _POOLS:
            return _POOLS[key]
        import psycopg
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        with psycopg.connect(url, autocommit=True) as c:
            c.execute(f'CREATE SCHEMA IF NOT EXISTS "{schema}"')

        def configure(conn):
            conn.execute(f'SET search_path TO "{schema}"')

        kwargs: dict[str, Any] = {"autocommit": True, "prepare_threshold": 0}
        if dict_rows:
            kwargs["row_factory"] = dict_row
        pool = ConnectionPool(url, min_size=1, max_size=int(os.environ.get("CODINGICT_DB_POOL", "4")),
                              kwargs=kwargs, configure=configure, check=ConnectionPool.check_connection,
                              open=True, name=f"codingict-{schema}-{'d' if dict_rows else 't'}")
        _POOLS[key] = pool
        return pool


@atexit.register
def close_pools() -> None:
    with _POOL_LOCK:
        for pool in _POOLS.values():
            try:
                pool.close(timeout=1)
            except Exception:  # shutting down anyway
                pass
        _POOLS.clear()
