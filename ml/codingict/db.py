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
DEFAULT_TENANT = "default"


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

    def __init__(self, sqlite_path: Path, url: str | None = None, schema: str | None = None,
                 tenant: str | None = None):
        self.url = url if url is not None else database_url()
        self.tenant = tenant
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

    def current_tenant(self) -> str:
        if self.tenant is not None:
            return self.tenant
        from . import tenant as tenancy
        return tenancy.current.get() or DEFAULT_TENANT

    def execute(self, sql: str, params: Any = ()) -> _Rows:
        if self.kind == "sqlite":
            with self._lock:  # one statement at a time on this connection, committed before the lock is released
                rows = self.conn.execute(sql, tuple(params)).fetchall()
                self.conn.commit()
                return _Rows(rows)
        with self.pool.connection() as conn:
            # Session-scoped, but set on every checkout before the statement so a pooled connection never
            # carries another request's tenant. RLS compares rows with current_setting('app.tenant').
            conn.execute("SELECT set_config('app.tenant', %s, false)", (self.current_tenant(),))
            cur = conn.execute(sql.replace("?", "%s"), tuple(params))
            return _Rows(cur.fetchall() if cur.description else [])

    def enable_rls(self, tables: list[str]) -> None:
        """Tenant row-level security on Postgres: rows are visible only when tenant_id matches
        current_setting('app.tenant'). A connection that never sets it sees no rows."""
        if self.kind != "postgres":
            return
        apply_rls(self.pool, self.schema, tables)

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


def apply_rls(pool, schema: str, tables: list[str]) -> list[str]:
    """Enable and force RLS, and install the tenant policy, on each table. Returns the SQL emitted."""
    if not _SCHEMA_OK.match(schema):
        raise ValueError(f"invalid schema identifier: {schema!r}")
    statements = []
    for table in tables:
        if not _SCHEMA_OK.match(table):
            raise ValueError(f"invalid table identifier: {table!r}")
        qualified = f'"{schema}"."{table}"'
        statements += [
            f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY",
            f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY",
            f"DROP POLICY IF EXISTS tenant_isolation ON {qualified}",
            f"CREATE POLICY tenant_isolation ON {qualified} FOR ALL "
            f"USING (tenant_id = current_setting('app.tenant', true)) "
            f"WITH CHECK (tenant_id = current_setting('app.tenant', true))",
        ]
    with pool.connection() as conn:
        for sql in statements:
            conn.execute(sql)
    return statements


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


def plain_pool(url: str, name: str, max_size: int = 2):
    """A small pool for a role that owns nothing here: no schema is created and no search_path is set, so every
    statement names its tables in full. Used for the assurance writer (assurance/pg.py)."""
    key = (url, f"plain:{name}", False)
    with _POOL_LOCK:
        if key in _POOLS:
            return _POOLS[key]
        from psycopg_pool import ConnectionPool
        pool = ConnectionPool(url, min_size=1, max_size=max_size, kwargs={"autocommit": True, "prepare_threshold": 0},
                              check=ConnectionPool.check_connection, open=True, name=f"codingict-{name}")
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
