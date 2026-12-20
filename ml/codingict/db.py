"""One small adapter so the same SQL runs on SQLite (local dev, tests) or PostgreSQL (production).

Set DATABASE_URL (for example Render's internal Postgres URL) and CodingICT keeps encounters, the
audit log, sign-in approvals, the LangGraph checkpoints (paused review threads) and the per-workspace
stores that use this module (QA audits, intake cases, TPA alert records, the billing outbox, US and India claims) in
Postgres, under its own schema (CODINGICT_DB_SCHEMA, default "codingict") so it can share an existing
database. Without DATABASE_URL it uses SQLite files under the artifacts directory: local development
and tests.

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
import time
from contextlib import contextmanager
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


def tenant_of(root: Path | str) -> str:
    """The tenant a workspace folder belongs to: <artifacts>/tenants/<tenant>, or the shared 'default' workspace."""
    p = Path(root)
    return p.name if p.parent.name == "tenants" else DEFAULT_TENANT


class _Rows:
    def __init__(self, rows: list[tuple], rowcount: int = -1):
        self._rows = rows
        self.rowcount = rowcount          # rows changed by an INSERT, UPDATE or DELETE

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)

    def __iter__(self):
        return iter(self._rows)


def _pg(sql: str) -> str:
    """SQL written SQLite style, as psycopg wants it: each '?' is a parameter, and a '%' in the text stays a '%'."""
    return sql.replace("%", "%%").replace("?", "%s")


def _rows(cur) -> _Rows:
    return _Rows(cur.fetchall() if cur.description else [], getattr(cur, "rowcount", -1))


class _Tx:
    """What DB.transaction() yields: execute(sql, params) on the one connection the transaction runs on, and
    lock(name), which makes every other transaction that locks the same name wait until this one ends. On SQLite the
    store's own lock already does that within the process, and a SQLite file has one process."""

    def __init__(self, run, lock):
        self.execute = run
        self.lock = lock


_READY: set[tuple] = set()      # (database, schema, table) already created and secured by this process
_READY_LOCK = threading.Lock()
_SQLITE_OPEN = threading.Lock()  # one SQLite file is opened at a time in this process (see DB._sqlite)
_SETUP_LOCK = threading.RLock()  # one store's tables are set up at a time in this process (see DB.setup_once)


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
        # A new file is switched to write-ahead logging by its first connection, and the switch needs the file to
        # itself: a second connection that opens it at that moment fails with "database is locked" at once, whatever
        # the timeout. Opening one at a time lets the first finish; after that the file stays in that mode.
        with _SQLITE_OPEN:
            conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
            # in that mode this connection and the checkpointer's don't block each other's reads
            conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def current_tenant(self) -> str:
        if self.tenant is not None:
            return self.tenant
        from . import tenant as tenancy
        return tenancy.current.get() or DEFAULT_TENANT

    def execute(self, sql: str, params: Any = ()) -> _Rows:
        if self.kind == "sqlite":
            with self._lock:  # one statement at a time on this connection, committed before the lock is released
                out = _rows(self.conn.execute(sql, tuple(params)))
                self.conn.commit()
                return out
        with self.pool.connection() as conn:
            # Session-scoped, but set on every checkout before the statement so a pooled connection never
            # carries another request's tenant. RLS compares rows with current_setting('app.tenant').
            conn.execute("SELECT set_config('app.tenant', %s, false)", (self.current_tenant(),))
            return _rows(conn.execute(_pg(sql), tuple(params)))

    @contextmanager
    def transaction(self):
        """Several statements that all happen or none do. Use only the yielded object inside the block:

            with db.transaction() as tx:
                tx.execute("UPDATE ...", (...))
                tx.execute("INSERT ...", (...))

        On PostgreSQL this is one connection and one transaction. On SQLite the store's single connection is held
        for the block and committed at the end. An exception rolls everything back and is raised again."""
        if self.kind == "sqlite":
            with self._lock:
                try:
                    yield _Tx(lambda sql, params=(): _rows(self.conn.execute(sql, tuple(params))), lambda name: None)
                    self.conn.commit()
                except BaseException:
                    self.conn.rollback()
                    raise
            return
        with self.pool.connection() as conn, conn.transaction():
            tenant = self.current_tenant()
            conn.execute("SELECT set_config('app.tenant', %s, false)", (tenant,))
            yield _Tx(lambda sql, params=(): _rows(conn.execute(_pg(sql), tuple(params))),
                      lambda name: conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                                                (f"{self.schema}:{tenant}:{name}",)))

    # ------------------------------------------------------------------ per-workspace stores
    # Stores that used to be one SQLite file per workspace (claims, QA audits, the billing outbox...) share these.
    # On PostgreSQL every such table carries the tenant, the tenant is part of every key, and row-level security keeps
    # tenants apart, so the store's own SQL does not have to mention tenants at all.

    def key(self, columns: str) -> str:
        """The columns of a unique key as this database has it: for PRIMARY KEY, UNIQUE and ON CONFLICT targets."""
        return f"tenant_id, {columns}" if self.kind == "postgres" else columns

    def store_table(self, table: str, columns: str, key: str, unique: tuple[str, ...] = ()) -> None:
        """Create one table of a per-workspace store if it is not there. Write the columns SQLite style."""
        if not _SCHEMA_OK.match(table):
            raise ValueError(f"invalid table identifier: {table!r}")
        if self.kind == "sqlite":
            extra = "".join(f", UNIQUE ({u})" for u in unique)
            self.execute(f"CREATE TABLE IF NOT EXISTS {table} ({columns}, PRIMARY KEY ({key}){extra})")
            return
        ready = (self.url, self.schema, table)
        with _READY_LOCK:
            if ready in _READY:
                return
            cols = re.sub(r"\bREAL\b", "DOUBLE PRECISION", columns)    # PostgreSQL's REAL is 4 bytes: too coarse for times
            extra = "".join(f", UNIQUE (tenant_id, {u})" for u in unique)
            self.execute(f"CREATE TABLE IF NOT EXISTS {table} ({cols}, "
                         "tenant_id TEXT NOT NULL DEFAULT current_setting('app.tenant', true), "
                         f"PRIMARY KEY (tenant_id, {key}){extra})")
            apply_rls(self.pool, self.schema, [table])
            _READY.add(ready)

    def adopt_sqlite(self, path: Path, store: str, tables: dict[str, tuple[str, tuple[str, ...]]]) -> int:
        """PostgreSQL only. Once per store and tenant, copy the rows of the workspace's old SQLite file in, in one
        transaction, and record that it was done. The file is left as it was. `tables` maps the table name in
        PostgreSQL to (its name in the file, its columns). Returns the rows copied: 0 when there was no file, or it
        was already done."""
        if self.kind != "postgres":
            return 0
        tenant = self.current_tenant()
        done = (self.url, self.schema, f"adopted:{store}:{tenant}")
        with _READY_LOCK:
            if done in _READY:
                return 0
        self.store_table("store_adoptions", "store TEXT NOT NULL, at REAL NOT NULL, row_count INTEGER NOT NULL, "
                                            "source TEXT", key="store")
        copied = 0
        with self.transaction() as tx:
            tx.lock(f"adopt:{store}")
            if not tx.execute("SELECT 1 FROM store_adoptions WHERE store = ?", (store,)).fetchone():
                if Path(path).is_file():
                    # Read-only: the file is never changed. If it cannot be read, nothing is copied or marked and
                    # the error is raised, so a store never starts empty beside data it failed to bring across.
                    src = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True, timeout=30)
                    try:
                        for table, (old, columns) in tables.items():
                            have = {r[1] for r in src.execute(f"PRAGMA table_info({old})")}
                            use = [c for c in columns if c in have]
                            if not use:
                                continue                       # the file never had this table
                            sql = (f"INSERT INTO {table} ({', '.join(use)}) VALUES ({', '.join('?' * len(use))}) "
                                   "ON CONFLICT DO NOTHING")
                            for row in src.execute(f"SELECT {', '.join(use)} FROM {old}"):
                                copied += tx.execute(sql, row).rowcount
                    finally:
                        src.close()
                tx.execute("INSERT INTO store_adoptions (store, at, row_count, source) VALUES (?, ?, ?, ?)",
                           (store, time.time(), copied, Path(path).name))
        with _READY_LOCK:
            _READY.add(done)
        return copied

    def enable_rls(self, tables: list[str], column: str = "tenant_id") -> None:
        """Tenant row-level security on Postgres: rows are visible only when the tenant column matches
        current_setting('app.tenant'). A connection that never sets it sees no rows. `column` is "tenant_id" for the
        tables store_table makes; older stores that keep their tenant in a column called "tenant" say so."""
        if self.kind != "postgres":
            return
        apply_rls(self.pool, self.schema, tables, column)

    def setup_once(self, name: str, make) -> None:
        """Run make() (create a store's tables and secure them) once per process and database. On SQLite every time:
        each workspace has its own file, and CREATE TABLE IF NOT EXISTS costs nothing there."""
        if self.kind != "postgres":
            make()
            return
        ready = (self.url, self.schema, f"setup:{name}")
        with _READY_LOCK:
            if ready in _READY:
                return
        # Two first requests at the same moment both got this far and both created the tables; on a schema that did
        # not have them yet, PostgreSQL then fails the second with a duplicate key in its catalogue. One set-up at a
        # time: the second waits, and finds it done. (Not under _READY_LOCK: make() may use store_table, which takes it.)
        with _SETUP_LOCK:
            with _READY_LOCK:
                if ready in _READY:
                    return
            make()
            with _READY_LOCK:
                _READY.add(ready)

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
        saver = PostgresSaver(tenant_view(postgres_pool(self.url, self.schema, dict_rows=True), self.current_tenant))
        saver.setup()
        ready = (self.url, self.schema, "setup:checkpoints")
        with _READY_LOCK:
            done = ready in _READY
        if not done:
            try:
                secure_checkpoints(self.pool, self.schema)
            except Exception as e:  # noqa: BLE001 - flows run as they did before; the preflight report shows the tables as open
                import logging
                logging.getLogger(__name__).error(
                    "the flow checkpoint tables could not be put under row-level security (%s): %s", type(e).__name__, e)
            else:
                with _READY_LOCK:
                    _READY.add(ready)
        return saver


RLS_POLICY = "tenant_isolation"
RLS_MARK = "codingict tenant policy v1"     # change this when the policy below changes: every table is then secured again


def rls_mark(column: str = "tenant_id") -> str:
    """The comment a secured table's policy carries. It names the column when that is not tenant_id, so a table whose
    policy compares another column is never taken for secured."""
    return RLS_MARK if column == "tenant_id" else f"{RLS_MARK} on {column}"


def _secured(conn, schema: str, table: str, column: str = "tenant_id") -> bool:
    """True when the table has row-level security on and forced, and this version of the tenant policy."""
    rows = conn.execute(
        "SELECT c.relrowsecurity AND c.relforcerowsecurity, obj_description(p.oid, 'pg_policy') "
        "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
        "LEFT JOIN pg_policy p ON p.polrelid = c.oid AND p.polname = %s "
        "WHERE n.nspname = %s AND c.relname = %s", (RLS_POLICY, schema, table)).fetchall()
    return bool(rows) and rows[0][0] is True and rows[0][1] == rls_mark(column)


def apply_rls(pool, schema: str, tables: list[str], column: str = "tenant_id") -> list[str]:
    """Enable and force RLS, and install the tenant policy, on each table that does not have them yet. Returns the SQL
    emitted: none for a table that is already secured. `column` is the table's tenant column.

    Each table is changed in one transaction. Done statement by statement, there is a moment after the old policy is
    dropped and before the new one exists, and in that moment PostgreSQL shows every other session an empty table and
    refuses its writes. Every process secures its tables when it starts, so that moment came with every deploy."""
    if not _SCHEMA_OK.match(schema):
        raise ValueError(f"invalid schema identifier: {schema!r}")
    for table in tables:
        if not _SCHEMA_OK.match(table):
            raise ValueError(f"invalid table identifier: {table!r}")
    if not _SCHEMA_OK.match(column):
        raise ValueError(f"invalid column identifier: {column!r}")
    emitted = []
    with pool.connection() as conn:
        for table in tables:
            if _secured(conn, schema, table, column):
                continue
            qualified = f'"{schema}"."{table}"'
            statements = [
                f"ALTER TABLE {qualified} ENABLE ROW LEVEL SECURITY",
                f"ALTER TABLE {qualified} FORCE ROW LEVEL SECURITY",
                f"DROP POLICY IF EXISTS {RLS_POLICY} ON {qualified}",
                f"CREATE POLICY {RLS_POLICY} ON {qualified} FOR ALL "
                f"USING ({column} = current_setting('app.tenant', true)) "
                f"WITH CHECK ({column} = current_setting('app.tenant', true))",
                f"COMMENT ON POLICY {RLS_POLICY} ON {qualified} IS '{rls_mark(column)}'",
            ]
            with conn.transaction():
                for sql in statements:
                    conn.execute(sql)
            emitted += statements
    return emitted


CHECKPOINT_TABLES = ("checkpoints", "checkpoint_blobs", "checkpoint_writes")
UNASSIGNED = "unassigned"       # the tenant of a saved thread whose id names no tenant: kept, shown to no workspace
_THREAD_TENANT = "^[a-z0-9][a-z0-9-]{0,59}:"      # the front of a thread id that names a tenant (tenant.root_for's rule)
# Tables that every tenant's sign-in or routing reads before a tenant is known. They are shared on purpose.
SHARED_TABLES = frozenset({"users", "checkpoint_migrations", "organisations", "organisation_memberships",
                           "organisation_service_accounts", "tenants", "tenant_members", "tenant_events"})


def secure_checkpoints(pool, schema: str) -> dict:
    """Put the flow saver's tables (LangGraph's checkpoints, their blobs and their pending writes) under the tenant
    policy. They hold the saved state of every paused note, its text included.

    The first time, in one transaction: each table gets a tenant_id; every saved row takes the tenant its thread id
    names; from then on the column fills itself from the tenant the connection names (the saver's connections name
    it: tenant_view), and row-level security is enabled and forced as on every other tenant table.

    A thread id names its tenant: graph.Workspace saves a thread as "<tenant>:<encounter id>", or as the bare
    encounter id in the shared workspace. An id with a colon whose front part cannot be a tenant goes to no workspace
    (UNASSIGNED): it is kept, and shown to nobody. Returns what was done; nothing when the tables were secured."""
    if not _SCHEMA_OK.match(schema):
        raise ValueError(f"invalid schema identifier: {schema!r}")
    out = {"secured": [], "assigned": 0, "unassigned": 0}

    def name(table: str) -> str:
        return f'"{schema}"."{table}"'

    def done(conn) -> bool:
        return all(_secured(conn, schema, t) for t in CHECKPOINT_TABLES)

    with pool.connection() as conn:
        if done(conn):
            return out
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{schema}:checkpoint-tenants",))
            if done(conn):                              # another process did it while this one waited
                return out
            for t in CHECKPOINT_TABLES:
                conn.execute(f"ALTER TABLE {name(t)} ADD COLUMN IF NOT EXISTS tenant_id TEXT")
                out["unassigned"] += conn.execute(
                    f"UPDATE {name(t)} SET tenant_id = %s WHERE tenant_id IS NULL AND position(':' in thread_id) > 0 "
                    f"AND thread_id !~ %s", (UNASSIGNED, _THREAD_TENANT)).rowcount
                out["assigned"] += conn.execute(
                    f"UPDATE {name(t)} SET tenant_id = CASE WHEN position(':' in thread_id) > 0 THEN split_part(thread_id, ':', 1) "
                    "ELSE %s END WHERE tenant_id IS NULL", (DEFAULT_TENANT,)).rowcount
                for sql in (f"ALTER TABLE {name(t)} ALTER COLUMN tenant_id SET DEFAULT current_setting('app.tenant', true)",
                            f"ALTER TABLE {name(t)} ALTER COLUMN tenant_id SET NOT NULL",
                            f"ALTER TABLE {name(t)} ENABLE ROW LEVEL SECURITY",
                            f"ALTER TABLE {name(t)} FORCE ROW LEVEL SECURITY",
                            f"DROP POLICY IF EXISTS {RLS_POLICY} ON {name(t)}",
                            f"CREATE POLICY {RLS_POLICY} ON {name(t)} FOR ALL "
                            "USING (tenant_id = current_setting('app.tenant', true)) "
                            "WITH CHECK (tenant_id = current_setting('app.tenant', true))",
                            f"COMMENT ON POLICY {RLS_POLICY} ON {name(t)} IS '{RLS_MARK}'"):
                    conn.execute(sql)
                out["secured"].append(t)
    if out["unassigned"]:
        import logging
        logging.getLogger(__name__).warning(
            "%d saved flow rows have a thread id that names no tenant; they are kept under the tenant %r and shown to no "
            "workspace", out["unassigned"], UNASSIGNED)
    return out


def rls_report(pool, schema: str) -> dict:
    """Which tables of the schema the database itself keeps tenants apart in: `secured` (row-level security on and
    forced, with the tenant policy), `shared` (shared on purpose: SHARED_TABLES) and `open` (anything else)."""
    with pool.connection() as conn:
        rows = conn.execute(
            "SELECT c.relname, c.relrowsecurity AND c.relforcerowsecurity AND EXISTS (SELECT 1 FROM pg_policy p "
            "WHERE p.polrelid = c.oid AND p.polname = %s AND obj_description(p.oid, 'pg_policy') LIKE %s) "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relkind = 'r' ORDER BY 1",
            (RLS_POLICY, RLS_MARK + "%", schema)).fetchall()
    out: dict[str, list[str]] = {"secured": [], "shared": [], "open": []}
    for table, secured in rows:
        out["secured" if secured else "shared" if table in SHARED_TABLES else "open"].append(table)
    return out


def tenant_view(pool, tenant):
    """What the flow checkpoint saver is given in place of the shared pool. LangGraph takes its connections itself, so
    DB.execute never gets to name the tenant on them. Every connection this lends comes from the shared pool with the
    tenant named on it first (`tenant` is called at each loan), as DB.execute does for every other statement."""
    from psycopg_pool import ConnectionPool

    class TenantView(ConnectionPool):
        def __init__(self):
            # Never opened: it lends the shared pool's connections and holds none of its own.
            super().__init__("", open=False, min_size=0, max_size=1, name="codingict-tenant-view")

        @contextmanager
        def connection(self, timeout: float | None = None):
            with pool.connection(timeout) as conn:
                conn.execute("SELECT set_config('app.tenant', %s, false)", (tenant(),))
                yield conn

    return TenantView()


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
    with _READY_LOCK:
        _READY.clear()      # tests drop their schemas with the pools: a later pool must create its tables again
    with _POOL_LOCK:
        for pool in _POOLS.values():
            try:
                pool.close(timeout=1)
            except Exception:  # shutting down anyway
                pass
        _POOLS.clear()
