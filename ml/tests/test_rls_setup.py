"""Securing a table with row-level security must never leave it without its policy, not even for a moment.

Every process secures its tables when it starts. Done statement by statement, there is an instant after DROP POLICY and
before CREATE POLICY in which PostgreSQL shows other sessions an empty table and refuses their writes: with two
processes running, as during every deploy, requests failed or found nothing. These tests need PostgreSQL."""
from __future__ import annotations

import os
import threading

import pytest

from codingict.db import DB, RLS_MARK, RLS_POLICY, apply_rls

APP = os.environ.get("DATABASE_URL")
postgres = pytest.mark.skipif(not APP, reason="needs PostgreSQL (DATABASE_URL)")


def _table(tmp_path, name: str = "rls_probe", rows: int = 20) -> DB:
    d = DB(tmp_path / "x.sqlite", tenant="alpha")
    d.store_table(name, "id TEXT NOT NULL, n INTEGER", key="id")
    for i in range(rows):
        d.execute(f"INSERT INTO {name} (id, n) VALUES (?,?)", (f"r{i}", i))
    return d


def _state(d: DB, table: str) -> tuple:
    return d.execute("SELECT c.relrowsecurity, c.relforcerowsecurity, obj_description(p.oid, 'pg_policy') "
                     "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                     "LEFT JOIN pg_policy p ON p.polrelid = c.oid AND p.polname = ? "
                     "WHERE n.nspname = ? AND c.relname = ?", (RLS_POLICY, d.schema, table)).fetchone()


def test_a_percent_sign_in_sql_is_a_percent_sign(tmp_path):
    """SQL is written once for both databases; psycopg reads '%' as the start of a parameter unless it is doubled."""
    d = DB(tmp_path / "x.sqlite", tenant="alpha")
    d.store_table("percent_probe", "id TEXT NOT NULL, n INTEGER", key="id")
    for i in range(4):
        d.execute("INSERT INTO percent_probe (id, n) VALUES (?,?)", (f"r{i}", i))
    d.execute("INSERT INTO percent_probe (id, n) VALUES (?,?)", ("100%", 9))
    assert d.execute("SELECT COUNT(*) FROM percent_probe WHERE id LIKE 'r%'").fetchone()[0] == 4
    assert d.execute("SELECT COUNT(*) FROM percent_probe WHERE id LIKE 'r%' AND n > ?", (1,)).fetchone()[0] == 2
    assert d.execute("SELECT n FROM percent_probe WHERE id = ?", ("100%",)).fetchone()[0] == 9
    with d.transaction() as tx:
        assert tx.execute("SELECT COUNT(*) FROM percent_probe WHERE id LIKE '%0%' AND n < ?", (5,)).fetchone()[0] == 1


@postgres
def test_a_table_that_is_already_secured_is_left_alone(tmp_path):
    d = _table(tmp_path)
    assert _state(d, "rls_probe") == (True, True, RLS_MARK)
    assert apply_rls(d.pool, d.schema, ["rls_probe"]) == []                       # nothing to do: no statement, no lock
    assert d.enable_rls(["rls_probe"]) is None and _state(d, "rls_probe") == (True, True, RLS_MARK)


@postgres
def test_a_table_secured_by_an_older_version_or_opened_up_is_secured_again(tmp_path):
    d = _table(tmp_path)
    q = f'"{d.schema}"."rls_probe"'
    d.execute(f"COMMENT ON POLICY {RLS_POLICY} ON {q} IS NULL")                    # as older versions left it
    emitted = apply_rls(d.pool, d.schema, ["rls_probe"])
    assert len(emitted) == 5 and emitted[3].startswith(f"CREATE POLICY {RLS_POLICY} ON {q} FOR ALL")
    assert _state(d, "rls_probe") == (True, True, RLS_MARK) and apply_rls(d.pool, d.schema, ["rls_probe"]) == []

    d.execute(f"ALTER TABLE {q} NO FORCE ROW LEVEL SECURITY")                      # the owner would see every tenant
    assert len(apply_rls(d.pool, d.schema, ["rls_probe"])) == 5 and _state(d, "rls_probe") == (True, True, RLS_MARK)
    d.execute(f"ALTER TABLE {q} DISABLE ROW LEVEL SECURITY")
    assert len(apply_rls(d.pool, d.schema, ["rls_probe"])) == 5 and _state(d, "rls_probe") == (True, True, RLS_MARK)
    d.execute(f"DROP POLICY {RLS_POLICY} ON {q}")
    assert len(apply_rls(d.pool, d.schema, ["rls_probe"])) == 5 and _state(d, "rls_probe") == (True, True, RLS_MARK)
    # and it still keeps tenants apart
    other = DB(tmp_path / "x.sqlite", tenant="beta")
    assert other.execute("SELECT COUNT(*) FROM rls_probe").fetchone()[0] == 0
    assert d.execute("SELECT COUNT(*) FROM rls_probe").fetchone()[0] == 20


@postgres
def test_securing_a_table_again_never_shows_it_empty_or_refuses_a_write(tmp_path):
    d = _table(tmp_path)
    q = f'"{d.schema}"."rls_probe"'
    stop, counts, refused = threading.Event(), set(), []

    def read():
        while not stop.is_set():
            counts.add(d.execute("SELECT COUNT(*) FROM rls_probe WHERE id LIKE 'r%'").fetchone()[0])

    def write():
        k = 0
        while not stop.is_set():
            k += 1
            try:
                d.execute("INSERT INTO rls_probe (id, n) VALUES (?,?)", (f"w{k}", k))
            except Exception as e:  # noqa: BLE001  the test counts them
                refused.append(str(e).split("\n")[0])
    threads = [threading.Thread(target=read), threading.Thread(target=read), threading.Thread(target=write)]
    for t in threads:
        t.start()
    try:
        for _ in range(60):
            d.execute(f"COMMENT ON POLICY {RLS_POLICY} ON {q} IS NULL")            # make each round do the work
            assert len(apply_rls(d.pool, d.schema, ["rls_probe"])) == 5
    finally:
        stop.set()
        for t in threads:
            t.join(30)
    assert refused == [] and counts == {20}
