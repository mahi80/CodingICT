"""Package 7 T1/T2: cross-tenant isolation fails closed on every store, and Postgres RLS denies
rows to a connection that has not set a tenant."""

from __future__ import annotations

import os
from contextlib import contextmanager

import pytest

from codingict import api, db as db_mod, tenant as tenancy
from codingict.db import DB, apply_rls
from codingict.graph import Workspace


# --------------------------------------------------------------------------- API, object storage, cache
def test_api_workspaces_are_separate_per_tenant_and_cached(tmp_path, monkeypatch):
    monkeypatch.setenv("MULTI_TENANT", "1")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "DEFAULT_MODEL", "test")
    (tmp_path / "models").mkdir()
    api.ws.cache_clear()
    try:
        alpha = api._tenant_ws("alpha-com")
        beta = api._tenant_ws("beta-com")
        assert alpha is not beta
        assert api._tenant_ws("alpha-com") is alpha
        assert alpha.root == tmp_path / "tenants" / "alpha-com"
        assert beta.root == tmp_path / "tenants" / "beta-com"
        assert alpha.conn.tenant == "alpha-com" and beta.conn.tenant == "beta-com"
        assert alpha.feedback_path != beta.feedback_path
        flow = {"id": "only-alpha", "name": "Alpha", "nodes": [], "edges": []}
        alpha.save_flow(flow)
        assert "only-alpha" in {f["id"] for f in alpha.flows()}
        assert "only-alpha" not in {f["id"] for f in beta.flows()}
        with pytest.raises(FileNotFoundError):
            beta.get_flow("only-alpha")
        # The request-scoped workspace follows the signed-in tenant, never the other one.
        tok = tenancy.current.set("alpha-com")
        try:
            assert api.ws() is alpha
            tenancy.current.set("beta-com")
            assert api.ws() is beta
        finally:
            tenancy.current.reset(tok)
        api.ws.cache_clear()
        assert api._tenant_ws("alpha-com") is not alpha
    finally:
        api.ws.cache_clear()


# --------------------------------------------------------------------------- database
def _insert_encounter(ws: Workspace, eid: str, flow_id: str) -> None:
    ws.conn.execute(
        "INSERT INTO encounters (id, created, flow_id, specialty, status, decision, router_score, "
        "n_codes, queue, preview, tenant_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (eid, 1.0, flow_id, "Unknown", "pending_review", None, 0.5, 0, None, "preview", ws.tenant),
    )


def test_database_rows_are_scoped_even_in_one_shared_sqlite_file(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    alpha = Workspace(tmp_path, tenant="alpha")
    beta = Workspace(tmp_path, tenant="beta")
    _insert_encounter(alpha, "shared-id", "alpha-flow")
    _insert_encounter(beta, "shared-id", "beta-flow")
    alpha._event("shared-id", "EncounterReceived", {"who": "alpha"})
    beta._event("shared-id", "EncounterReceived", {"who": "beta"})
    raw = DB(tmp_path / "workflow.sqlite")
    assert raw.execute("SELECT COUNT(*) FROM encounters").fetchone()[0] == 2
    assert raw.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 2

    assert [e["encounter_id"] for e in alpha.encounters()] == ["shared-id"]
    assert alpha._flow_of("shared-id") == "alpha-flow"
    assert beta._flow_of("shared-id") == "beta-flow"
    assert [e["payload"]["who"] for e in alpha.audit("shared-id")] == ["alpha"]
    assert [e["payload"]["who"] for e in beta.audit("shared-id")] == ["beta"]
    assert alpha.stats() == {"pending_review": 1} and beta.stats() == {"pending_review": 1}

    gamma = Workspace(tmp_path, tenant="gamma")
    assert gamma.encounters() == [] and gamma.stats() == {}
    assert gamma._flow_of("shared-id") is None and gamma.audit("shared-id") == []


# --------------------------------------------------------------------------- Postgres RLS
class _FakeCursor:
    description = None

    def fetchall(self):
        return []


class _FakePGConn:
    def __init__(self, log):
        self.log = log

    def execute(self, sql, params=None):
        self.log.append((sql, params))
        return _FakeCursor()

    @contextmanager
    def transaction(self):
        yield


class _FakePGPool:
    def __init__(self):
        self.log: list[tuple] = []
        self._conn = _FakePGConn(self.log)

    @contextmanager
    def connection(self):
        yield self._conn


def test_T2_postgres_execute_sets_tenant_before_every_query_and_rls_ddl_is_complete():
    pool = _FakePGPool()
    db = DB.__new__(DB)
    db.kind, db.pool, db.tenant, db.url, db.schema, db._lock = "postgres", pool, "alpha", "postgresql://x", "sec", db_mod.threading.RLock()
    db.execute("SELECT * FROM encounters WHERE id=?", ("e1",))
    assert pool.log[0] == ("SELECT set_config('app.tenant', %s, false)", ("alpha",))
    assert pool.log[1] == ("SELECT * FROM encounters WHERE id=%s", ("e1",))

    db.tenant = None
    tok = tenancy.current.set("beta")
    try:
        db.execute("SELECT 1")
        assert pool.log[2] == ("SELECT set_config('app.tenant', %s, false)", ("beta",))
    finally:
        tenancy.current.reset(tok)
    db.execute("SELECT 1")
    assert pool.log[4] == ("SELECT set_config('app.tenant', %s, false)", (db_mod.DEFAULT_TENANT,))

    pool.log.clear()
    db.schema = "tenant_schema"
    db.enable_rls(["encounters", "events"])
    statements = [s for s, _ in pool.log]
    for table in ("encounters", "events"):
        q = f'"tenant_schema"."{table}"'
        assert f"ALTER TABLE {q} ENABLE ROW LEVEL SECURITY" in statements
        assert f"ALTER TABLE {q} FORCE ROW LEVEL SECURITY" in statements
        assert any(s.startswith(f"CREATE POLICY tenant_isolation ON {q}") and
                   "current_setting('app.tenant', true)" in s and "USING" in s and "WITH CHECK" in s
                   for s in statements)
    with pytest.raises(ValueError):
        apply_rls(pool, "bad-schema", ["encounters"])
    with pytest.raises(ValueError):
        apply_rls(pool, "public", ["encounters; DROP TABLE users"])


def test_T2_sqlite_workspace_does_not_emit_postgres_rls(tmp_path):
    ws = Workspace(tmp_path, tenant="alpha", db_url="")
    assert ws.conn.kind == "sqlite"
    assert ws.conn.enable_rls(["encounters"]) is None


@pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="live PostgreSQL RLS test needs DATABASE_URL")
def test_T2_live_postgres_rls_hides_rows_without_tenant(tmp_path, monkeypatch):
    import psycopg

    schema = db_mod.db_schema()
    ws = Workspace(tmp_path, db_url=os.environ["DATABASE_URL"], db_schema=schema, tenant="tenant-rls")
    _insert_encounter(ws, "rls-e1", "flow")
    ws._event("rls-e1", "EncounterReceived", {})
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        conn.execute(f'SET search_path TO "{schema}"')
        assert conn.execute("SELECT COUNT(*) FROM encounters").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
        conn.execute("SELECT set_config('app.tenant', 'tenant-rls', false)")
        assert conn.execute("SELECT COUNT(*) FROM encounters").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 1
        conn.execute("SELECT set_config('app.tenant', 'other-tenant', false)")
        assert conn.execute("SELECT COUNT(*) FROM encounters").fetchone()[0] == 0
    assert len(ws.encounters()) == 1 and len(ws.audit("rls-e1")) == 1
