"""A PostgreSQL home for the assurance log and controls, where database roles keep the coding path out.

Three roles:

  owner   creates the schema, tables, triggers and grants once (`python -m codingict.assurance.pg`). Not used at
          run time, so no running process holds a login that could rewrite history.
  writer  ASSURANCE_DATABASE_URL. The assurance worker and an admin's restore. May add log entries and change the
          controls; may not change or delete a log entry.
  reader  DATABASE_URL: the application, coding path included. May only read, and only its own tenant's rows.

A trigger refuses UPDATE, DELETE and TRUNCATE on the log for everyone, and the hash chain still shows any edit made by
someone who removes the trigger. `separation()` asks the server whether all of this is actually true, so the claim is
checked on the running system rather than assumed.

Off unless ASSURANCE_DATABASE_URL is set: the store is then the hash-chained file it always was.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$-]{0,62}$")
GENESIS = "0" * 64
FILE_NOTE = ("the assurance log is a file the application process can write: it is tamper-evident (hash-chained), "
             "not access-controlled")
_adopted: set[tuple[str, str]] = set()
_adopt_lock = threading.Lock()
_cache: dict[str, tuple[float, dict]] = {}


def writer_url() -> str | None:
    return (os.environ.get("ASSURANCE_DATABASE_URL") or "").strip() or None


def enabled() -> bool:
    return writer_url() is not None


def schema() -> str:
    from ..db import db_schema
    s = f"{db_schema()}_assurance"
    if len(s) > 63:
        raise ValueError("CODINGICT_DB_SCHEMA is too long to add '_assurance' to")
    return s


def role_of(url: str | None) -> str | None:
    """The database role a connection URL signs in as."""
    if not url:
        return None
    return unquote(urlparse(url).username or "") or None


def tenant_key(root: Path | str) -> str:
    """One chain per workspace: the tenant's folder name, or 'default' for the shared workspace."""
    from ..db import DEFAULT_TENANT
    p = Path(root)
    return p.name if p.parent.name == "tenants" else DEFAULT_TENANT


def _q(name: str) -> str:
    if not _IDENT.match(name or ""):
        raise ValueError(f"not a plain database identifier: {name!r}")
    return f'"{name}"'


def _t(table: str) -> str:
    return f"{_q(schema())}.{_q(table)}"


# ------------------------------------------------------------------------------------------------ setup (owner)

def setup_sql(schema_name: str, writer: str, reader: str) -> list[str]:
    """Everything the owner runs once. Safe to run again: it re-applies ownership of nothing, and resets the grants,
    policies and triggers to exactly these."""
    s, w, r = _q(schema_name), _q(writer), _q(reader)
    if writer == reader:
        raise ValueError("the writer and the reader must be different database roles")
    log, controls = f"{s}.log", f"{s}.controls"
    out = [
        f"CREATE SCHEMA IF NOT EXISTS {s}",
        f"""CREATE TABLE IF NOT EXISTS {log} (
            seq BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            tenant_id TEXT NOT NULL, at DOUBLE PRECISION NOT NULL, kind TEXT NOT NULL,
            prev TEXT NOT NULL, hash TEXT NOT NULL, entry TEXT NOT NULL,
            UNIQUE (tenant_id, prev), UNIQUE (tenant_id, hash))""",
        f"""CREATE TABLE IF NOT EXISTS {controls} (
            tenant_id TEXT PRIMARY KEY, body TEXT NOT NULL, updated DOUBLE PRECISION NOT NULL)""",
        f"""CREATE OR REPLACE FUNCTION {s}.append_only() RETURNS trigger LANGUAGE plpgsql AS $fn$
            BEGIN
              RAISE EXCEPTION 'the assurance log is append-only' USING ERRCODE = 'insufficient_privilege';
            END $fn$""",
        f"DROP TRIGGER IF EXISTS log_no_change ON {log}",
        f"CREATE TRIGGER log_no_change BEFORE UPDATE OR DELETE ON {log} FOR EACH ROW EXECUTE FUNCTION {s}.append_only()",
        f"DROP TRIGGER IF EXISTS log_no_truncate ON {log}",
        f"CREATE TRIGGER log_no_truncate BEFORE TRUNCATE ON {log} FOR EACH STATEMENT EXECUTE FUNCTION {s}.append_only()",
        f"REVOKE ALL ON SCHEMA {s} FROM PUBLIC",
        f"REVOKE ALL ON ALL TABLES IN SCHEMA {s} FROM PUBLIC",
        f"REVOKE ALL ON SCHEMA {s} FROM {w}, {r}",
        f"REVOKE ALL ON {log}, {controls} FROM {w}, {r}",
        f"GRANT USAGE ON SCHEMA {s} TO {w}, {r}",
        f"GRANT SELECT, INSERT ON {log} TO {w}",
        f"GRANT SELECT, INSERT, UPDATE ON {controls} TO {w}",
        f"GRANT SELECT ON {log}, {controls} TO {r}",
    ]
    for t in (log, controls):
        out += [
            f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY",
            f"DROP POLICY IF EXISTS reader_own_tenant ON {t}",
            (f"CREATE POLICY reader_own_tenant ON {t} FOR SELECT TO {r} "
             f"USING (tenant_id = current_setting('app.tenant', true))"),
            f"DROP POLICY IF EXISTS writer_all ON {t}",
            f"CREATE POLICY writer_all ON {t} FOR ALL TO {w} USING (true) WITH CHECK (true)",
        ]
    return out


def apply_setup(admin_url: str, schema_name: str, writer: str, reader: str) -> int:
    import psycopg
    statements = setup_sql(schema_name, writer, reader)
    # One transaction: run again on a live system, the log is never without its policies, not even for a moment
    # (between a DROP POLICY and its CREATE POLICY the reader would see an empty log and the writer be refused).
    with psycopg.connect(admin_url, autocommit=True) as conn, conn.transaction():
        for sql in statements:
            conn.execute(sql)
    _cache.clear()
    return len(statements)


# ------------------------------------------------------------------------------------------------ connections

def _writer():
    from ..db import plain_pool
    return plain_pool(writer_url(), "assurance-writer")


def _reader():
    """The application's own pool and role. Without DATABASE_URL there is no application role, so reads use the writer."""
    from ..db import database_url, db_schema, postgres_pool
    url = database_url()
    return postgres_pool(url, db_schema()) if url else _writer()


def _read(tenant: str, sql: str, params: tuple = ()) -> list[tuple]:
    with _reader().connection() as conn:
        conn.execute("SELECT set_config('app.tenant', %s, false)", (tenant,))
        return conn.execute(sql, params).fetchall()


def _write(sql: str, params: tuple = ()) -> list[tuple]:
    with _writer().connection() as conn:
        cur = conn.execute(sql, params)
        return cur.fetchall() if cur.description else []


# ------------------------------------------------------------------------------------------------ log

def log_entries(tenant: str) -> list[dict]:
    return [json.loads(e) for (e,) in _read(tenant, f"SELECT entry FROM {_t('log')} WHERE tenant_id = %s ORDER BY seq",
                                            (tenant,))]


def _lock(conn, tenant: str) -> None:
    """One writer at a time per tenant, across processes, until the transaction ends."""
    conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{schema()}:{tenant}",))


def _insert(conn, tenant: str, entry: dict) -> None:
    conn.execute(f"INSERT INTO {_t('log')} (tenant_id, at, kind, prev, hash, entry) VALUES (%s, %s, %s, %s, %s, %s)",
                 (tenant, float(entry["at"]), entry["kind"], entry["prev"], entry["hash"],
                  json.dumps(entry, sort_keys=True, default=str)))


def _next(conn, tenant: str, kind: str, body: dict, digest) -> dict:
    head = conn.execute(f"SELECT hash FROM {_t('log')} WHERE tenant_id = %s ORDER BY seq DESC LIMIT 1",
                        (tenant,)).fetchone()
    entry = {"kind": kind, "at": time.time(), "prev": head[0] if head else GENESIS, **body}
    entry["hash"] = digest(entry)
    _insert(conn, tenant, entry)
    return entry


def log_append(tenant: str, kind: str, body: dict, digest) -> dict:
    """Add one entry at the head of the tenant's chain. The head is read and the entry written under one lock, so
    writers in any number of processes take turns. UNIQUE (tenant_id, prev) would refuse a fork regardless."""
    with _writer().connection() as conn, conn.transaction():
        _lock(conn, tenant)
        return _next(conn, tenant, kind, body, digest)


def adopt(root: Path | str, file_entries: list[dict], file_controls: str | None, digest) -> int:
    """The first time a workspace writes in PostgreSQL mode, carry its file log over with every hash unchanged, so
    the chain continues instead of starting again. One transaction: all of it or none. Returns the entries carried."""
    tenant = tenant_key(root)
    key = (schema(), tenant)
    with _adopt_lock:
        if key in _adopted:
            return 0
        n = 0
        with _writer().connection() as conn, conn.transaction():
            _lock(conn, tenant)
            if not conn.execute(f"SELECT 1 FROM {_t('log')} WHERE tenant_id = %s LIMIT 1", (tenant,)).fetchone():
                prev = GENESIS
                for i, e in enumerate(file_entries, 1):     # never import a chain that is already broken
                    if e.get("prev") != prev or digest(e) != e.get("hash"):
                        from .store import TamperedError
                        raise TamperedError(f"assurance log broken at entry {i}: not carried over to PostgreSQL")
                    prev = e["hash"]
                for e in file_entries:
                    _insert(conn, tenant, e)
                    n += 1
                if n:
                    _next(conn, tenant, "adopted_file_log", {"entries": n, "head": prev}, digest)
            if file_controls is not None:
                conn.execute(f"INSERT INTO {_t('controls')} (tenant_id, body, updated) VALUES (%s, %s, %s) "
                             "ON CONFLICT (tenant_id) DO NOTHING", (tenant, file_controls, time.time()))
        _adopted.add(key)
        return n


# ------------------------------------------------------------------------------------------------ controls

def controls_load(tenant: str) -> str | None:
    rows = _read(tenant, f"SELECT body FROM {_t('controls')} WHERE tenant_id = %s", (tenant,))
    return rows[0][0] if rows else None


def controls_save(tenant: str, body: str) -> None:
    _write(f"INSERT INTO {_t('controls')} (tenant_id, body, updated) VALUES (%s, %s, %s) "
           "ON CONFLICT (tenant_id) DO UPDATE SET body = excluded.body, updated = excluded.updated",
           (tenant, body, time.time()))


def controls_update(tenant: str, change, start: str) -> str:
    """Read, change and write the tenant's controls in one transaction on the writer's connection. `start` is the
    body used when the tenant has no row yet. Returns the new body."""
    table = _t("controls")
    with _writer().connection() as conn, conn.transaction():
        conn.execute(f"INSERT INTO {table} (tenant_id, body, updated) VALUES (%s, %s, %s) "
                     "ON CONFLICT (tenant_id) DO NOTHING", (tenant, start, time.time()))
        body = conn.execute(f"SELECT body FROM {table} WHERE tenant_id = %s FOR UPDATE", (tenant,)).fetchone()[0]
        new = change(body)
        conn.execute(f"UPDATE {table} SET body = %s, updated = %s WHERE tenant_id = %s", (new, time.time(), tenant))
        return new


# ------------------------------------------------------------------------------------------------ is it separated?

def separation(fresh: bool = False) -> dict:
    """Ask the server whether the application's role is really kept out. Cached for a minute."""
    from ..db import database_url
    if not enabled():
        return {"mode": "file", "separated": False, "problems": [FILE_NOTE]}
    key = f"{writer_url()}|{database_url()}|{schema()}"
    hit = _cache.get(key)
    if hit and not fresh and time.time() - hit[0] < 60:
        return hit[1]
    reader, writer, s = role_of(database_url()), role_of(writer_url()), schema()
    out: dict = {"mode": "postgres", "schema": s, "reader": reader, "writer": writer, "owner": None,
                 "separated": False, "problems": []}
    bad = out["problems"]
    try:
        if not reader:
            bad.append("the application does not use PostgreSQL (DATABASE_URL is not set), so there is no "
                       "application role to keep out")
        elif reader == writer:
            bad.append(f"the application and the assurance writer sign in as the same role ({reader})")
        tables = dict(_write(
            "SELECT c.relname, pg_get_userbyid(c.relowner) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = %s AND c.relname IN ('log', 'controls') AND c.relkind = 'r'", (s,)))
        if set(tables) != {"log", "controls"}:
            bad.append(f"the assurance tables are not set up in schema {s}: run python -m codingict.assurance.pg")
        else:
            out["owner"] = tables["log"]
            nsp = _write("SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = %s", (s,))[0][0]
            for role, label in ((reader, "the application role"), (writer, "the writer role")):
                if role and role in (tables["log"], tables["controls"], nsp):
                    bad.append(f"{label} ({role}) owns the assurance schema or a table, so it can change anything in it")
            log, controls = f"{_q(s)}.log", f"{_q(s)}.controls"
            if reader and reader != writer:
                for table, name in ((log, "log"), (controls, "controls")):
                    for priv in ("INSERT", "UPDATE", "DELETE", "TRUNCATE"):
                        if _write("SELECT has_table_privilege(%s, %s, %s)", (reader, table, priv))[0][0]:
                            bad.append(f"the application role ({reader}) has {priv} on the assurance {name}")
                if _write("SELECT has_schema_privilege(%s, %s, 'CREATE')", (reader, s))[0][0]:
                    bad.append(f"the application role ({reader}) can create objects in the assurance schema")
                if not (_write("SELECT has_schema_privilege(%s, %s, 'USAGE')", (reader, s))[0][0] and all(
                        _write("SELECT has_table_privilege(%s, %s, 'SELECT')", (reader, t))[0][0] for t in (log, controls))):
                    bad.append(f"the application role ({reader}) cannot read the assurance controls, so auto-coding is "
                               f"paused: run the setup again with --reader {reader}")
            for priv in ("UPDATE", "DELETE", "TRUNCATE"):
                if writer and _write("SELECT has_table_privilege(%s, %s, %s)", (writer, log, priv))[0][0]:
                    bad.append(f"the writer role ({writer}) has {priv} on the assurance log")
            enabled_triggers = {n for (n, e) in _write(
                "SELECT t.tgname, t.tgenabled FROM pg_trigger t WHERE t.tgrelid = %s::regclass AND NOT t.tgisinternal",
                (log,)) if e != "D"}
            if not {"log_no_change", "log_no_truncate"} <= enabled_triggers:
                bad.append("the append-only triggers on the assurance log are missing or disabled")
        roles = {n: (su, cr, by) for n, su, cr, by in _write(
            "SELECT rolname, rolsuper, rolcreaterole, rolbypassrls FROM pg_roles WHERE rolname = ANY(%s)",
            ([x for x in (reader, writer) if x],))}
        if reader and reader != writer and reader in roles:
            su, cr, by = roles[reader]
            if su:
                bad.append(f"the application role ({reader}) is a superuser: privileges do not bind it")
            if cr:
                bad.append(f"the application role ({reader}) can manage roles, so it could give itself the writer's rights")
            if by:
                bad.append(f"the application role ({reader}) bypasses row-level security")
            for other, label in ((writer, "writer"), (out["owner"], "owner")):
                if other and other != reader and not su and _write(
                        "SELECT pg_has_role(%s, %s, 'MEMBER')", (reader, other))[0][0]:
                    bad.append(f"the application role ({reader}) is a member of the {label} role ({other})")
        if writer in roles and roles[writer][0]:
            bad.append(f"the writer role ({writer}) is a superuser: the append-only trigger is its only limit")
    except Exception as e:  # noqa: BLE001 - an unreachable or half-set-up store is "not separated", with the reason
        bad.append(f"the separation check could not run ({type(e).__name__})")
    out["separated"] = not bad
    _cache[key] = (time.time(), out)
    return out


# ------------------------------------------------------------------------------------------------ owner's command

def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(
        prog="python -m codingict.assurance.pg",
        description="Create the assurance schema, tables, triggers and grants. Run once by the database owner. "
                    "With --print nothing is changed: the SQL is written out for you to run yourself.")
    ap.add_argument("--writer", help="writer role (default: the user in ASSURANCE_DATABASE_URL)")
    ap.add_argument("--reader", help="application role (default: the user in DATABASE_URL)")
    ap.add_argument("--schema", help="assurance schema (default: CODINGICT_DB_SCHEMA + '_assurance')")
    ap.add_argument("--print", action="store_true", dest="show", help="print the SQL instead of running it")
    a = ap.parse_args(argv)
    from ..db import database_url
    writer, reader = a.writer or role_of(writer_url()), a.reader or role_of(database_url())
    if not writer or not reader:
        print("Name the roles with --writer and --reader, or set ASSURANCE_DATABASE_URL and DATABASE_URL.")
        return 2
    try:
        statements = setup_sql(a.schema or schema(), writer, reader)
    except ValueError as e:
        print(f"Not done: {e}")
        return 2
    if a.show:
        print(";\n".join(" ".join(s.split()) for s in statements) + ";")
        return 0
    admin = (os.environ.get("ASSURANCE_ADMIN_URL") or "").strip()
    if not admin:
        print("Set ASSURANCE_ADMIN_URL to the owner's connection URL, or use --print and run the SQL yourself.")
        return 2
    n = apply_setup(admin, a.schema or schema(), writer, reader)
    print(f"Done: {n} statements. The owner is {role_of(admin)}; writer {writer}; reader {reader}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
