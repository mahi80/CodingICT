"""The flow saver's tables under the tenant policy (PostgreSQL). LangGraph keeps the saved state of every paused note
there, its text included, under a thread id: "<tenant>:<encounter id>", or the bare encounter id in the shared
workspace. Until now only that naming kept tenants apart: a saver asked for any thread id would return it. Now the
database gives a saver its own tenant's threads and no others."""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from codingict import db, demo, preflight
from codingict.db import CHECKPOINT_TABLES, DB, RLS_MARK, RLS_POLICY, UNASSIGNED
from codingict.graph import Workspace

APP = os.environ.get("DATABASE_URL")
postgres = pytest.mark.skipif(not APP, reason="needs PostgreSQL (DATABASE_URL)")
ROOT = Path(__file__).resolve().parents[2]
SPEC = json.loads(demo.CASES.read_text())
REVIEW = next(c["text"] for c in SPEC["cases"] if c["expect"] == "review")


@pytest.fixture(autouse=True)
def _second_opinion_agrees(monkeypatch):
    from codingict import llm as llm_mod
    monkeypatch.setattr(llm_mod, "review_codes", lambda *a, **k: {
        "agree": True, "missing_codes": [], "unsupported_codes": [], "em_agree": True, "suggested_em": None,
        "confidence": 1.0, "rationale": "test second opinion agrees", "provider": "test", "model": "test"})


def _space(tmp_path: Path, name: str) -> Workspace:
    root = tmp_path / "tenants" / name
    if not (root / "models").exists():
        shutil.copytree(ROOT / "artifacts/models/synthetic-v1", root / "models/synthetic-v1")
    return Workspace(root, default_model="synthetic-v1", tenant=name)


def _paused(ws: Workspace) -> str:
    """A note that stops for a coder: its state is saved, to be picked up when the coder decides."""
    eid = ws.submit(REVIEW, demo.showcase_flow(ws, "autonomous-coding"), None, "coder@x.test", None, SPEC["date_of_service"])["encounter_id"]
    assert ws.view(eid)["status"] == "pending_review"
    return eid


def _sql(sql: str, params: tuple | None = None, tenant: str | None = None):
    import psycopg
    with psycopg.connect(APP, autocommit=True) as c:
        c.execute(f'SET search_path TO "{db.db_schema()}"')
        if tenant is not None:
            c.execute("SELECT set_config('app.tenant', %s, false)", (tenant,))
        cur = c.execute(sql, params)
        return cur.fetchall() if cur.description else []


def _state(table: str):
    return _sql("SELECT c.relrowsecurity, c.relforcerowsecurity, (SELECT obj_description(p.oid, 'pg_policy') FROM pg_policy p "
                "WHERE p.polrelid = c.oid AND p.polname = %s) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = %s AND c.relname = %s", (RLS_POLICY, db.db_schema(), table))[0]


def _thread(ws: Workspace, thread: str):
    """What a workspace's saver returns when asked for a thread by its full id."""
    return ws.saver.get_tuple({"configurable": {"thread_id": thread}})


def _as_before(tmp_path: Path, monkeypatch) -> tuple[str, str]:
    """The database as the code before this left it: saved threads of two tenants in tables with no tenant column."""
    real = db.secure_checkpoints
    monkeypatch.setattr(db, "secure_checkpoints", lambda pool, schema: {"secured": [], "assigned": 0, "unassigned": 0})
    ea, eb = _paused(_space(tmp_path, "alpha")), _paused(_space(tmp_path, "beta"))
    monkeypatch.setattr(db, "secure_checkpoints", real)
    assert _sql("SELECT count(*) FROM information_schema.columns WHERE table_schema = %s AND table_name = 'checkpoints' "
                "AND column_name = 'tenant_id'", (db.db_schema(),))[0][0] == 0
    assert _state("checkpoints") == (False, False, None) and _sql("SELECT count(DISTINCT thread_id) FROM checkpoints")[0][0] == 2
    db.close_pools()                                         # the next workspace starts as a new process would
    return ea, eb


@postgres
def test_the_database_keeps_each_workspaces_saved_threads_apart(tmp_path):
    a, b = _space(tmp_path, "alpha"), _space(tmp_path, "beta")
    ea, eb = _paused(a), _paused(b)
    for table in CHECKPOINT_TABLES:
        assert _state(table) == (True, True, RLS_MARK), table
        assert _sql(f"SELECT count(*) FROM {table}")[0][0] == 0, table                     # no tenant named: nothing
        assert set(_sql(f"SELECT DISTINCT thread_id, tenant_id FROM {table}", tenant="alpha")) <= {(f"alpha:{ea}", "alpha")}, table
        assert set(_sql(f"SELECT DISTINCT thread_id, tenant_id FROM {table}", tenant="beta")) <= {(f"beta:{eb}", "beta")}, table
    assert _sql("SELECT DISTINCT thread_id FROM checkpoints", tenant="alpha") == [(f"alpha:{ea}",)]
    assert _sql("SELECT count(*) FROM checkpoint_blobs", tenant="beta")[0][0] > 0
    # Asked for another tenant's thread by its full id, a saver finds nothing. Before, it found it.
    assert _thread(a, f"alpha:{ea}") is not None and _thread(b, f"beta:{eb}") is not None
    assert _thread(a, f"beta:{eb}") is None and _thread(b, f"alpha:{ea}") is None
    import psycopg
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):
        _sql("UPDATE checkpoints SET tenant_id = 'beta'", tenant="alpha")                  # nor can one hand a thread to another
    assert _sql("DELETE FROM checkpoint_blobs WHERE thread_id = %s RETURNING 1", (f"beta:{eb}",), tenant="alpha") == []
    # And each coder still finishes the note that was waiting.
    assert a.review(ea, "approve", reviewer="lead@x.test")["status"] == "finalized"
    assert b.review(eb, "approve", reviewer="lead@x.test")["status"] == "finalized"


@postgres
def test_threads_saved_before_this_go_to_the_tenant_their_id_names(tmp_path, monkeypatch):
    ea, eb = _as_before(tmp_path, monkeypatch)
    shared = _space_shared(tmp_path, monkeypatch)            # and one in the shared workspace, whose thread id is bare
    assert _thread(_space(tmp_path, "alpha"), f"beta:{eb}") is not None      # as it was: any saver finds any thread
    db.close_pools()
    copy = ("INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, checkpoint, metadata) "
            "SELECT %s, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, checkpoint, metadata FROM checkpoints "
            "WHERE thread_id = %s ORDER BY checkpoint_id LIMIT 1")
    _sql(copy, ("Not A Tenant:enc-1", f"alpha:{ea}"))         # an id whose front part cannot be a tenant
    before = {t: _sql(f"SELECT count(*) FROM {t}")[0][0] for t in CHECKPOINT_TABLES}

    out = db.secure_checkpoints(DB(tmp_path / "x.sqlite").pool, db.db_schema())
    assert out == {"secured": list(CHECKPOINT_TABLES), "assigned": sum(before.values()) - 1, "unassigned": 1}
    assert db.secure_checkpoints(DB(tmp_path / "x.sqlite").pool, db.db_schema()) == {"secured": [], "assigned": 0, "unassigned": 0}
    for t in CHECKPOINT_TABLES:                              # every row is still there, each under one tenant
        assert _state(t) == (True, True, RLS_MARK) and _sql(f"SELECT count(*) FROM {t}")[0][0] == 0
        by_tenant = {name: _sql(f"SELECT count(*) FROM {t}", tenant=name)[0][0] for name in ("alpha", "beta", "default", UNASSIGNED)}
        assert sum(by_tenant.values()) == before[t] and (by_tenant["alpha"] > 0 or t == "checkpoint_writes"), (t, by_tenant)
    assert _sql("SELECT DISTINCT thread_id FROM checkpoints", tenant="alpha") == [(f"alpha:{ea}",)]
    assert _sql("SELECT DISTINCT thread_id FROM checkpoints", tenant="beta") == [(f"beta:{eb}",)]
    assert _sql("SELECT DISTINCT thread_id FROM checkpoints", tenant="default") == [(shared,)]
    assert _sql("SELECT thread_id FROM checkpoints", tenant=UNASSIGNED) == [("Not A Tenant:enc-1",)]
    # A restarted application finds each note where it paused, and a new note saves its state under its own tenant.
    a, b = _space(tmp_path, "alpha"), _space(tmp_path, "beta")
    assert _thread(a, f"beta:{eb}") is None and _thread(a, shared) is None and _thread(b, "Not A Tenant:enc-1") is None
    assert a.review(ea, "approve", reviewer="lead@x.test")["status"] == "finalized"
    assert b.review(eb, "approve", reviewer="lead@x.test")["status"] == "finalized"
    later = _paused(b)
    assert _sql("SELECT DISTINCT tenant_id FROM checkpoints WHERE thread_id = %s", (f"beta:{later}",), tenant="beta") == [("beta",)]
    whole = Workspace(tmp_path, default_model="synthetic-v1")
    assert whole.review(shared, "approve", reviewer="lead@x.test")["status"] == "finalized"


def _space_shared(tmp_path: Path, monkeypatch) -> str:
    """A paused note in the shared workspace, saved the way the code before this saved it."""
    real = db.secure_checkpoints
    monkeypatch.setattr(db, "secure_checkpoints", lambda pool, schema: {"secured": [], "assigned": 0, "unassigned": 0})
    if not (tmp_path / "models").exists():
        shutil.copytree(ROOT / "artifacts/models/synthetic-v1", tmp_path / "models/synthetic-v1")
    eid = _paused(Workspace(tmp_path, default_model="synthetic-v1"))
    monkeypatch.setattr(db, "secure_checkpoints", real)
    return eid


@postgres
def test_securing_is_all_or_nothing_and_a_failure_leaves_the_flows_working(tmp_path, monkeypatch, caplog):
    ea, _ = _as_before(tmp_path, monkeypatch)
    _sql("INSERT INTO checkpoints (thread_id, checkpoint_ns, checkpoint_id, type, checkpoint, metadata) "
         "SELECT 'Not A Tenant:enc-1', checkpoint_ns, checkpoint_id, type, checkpoint, metadata FROM checkpoints WHERE thread_id = %s LIMIT 1",
         (f"alpha:{ea}",))
    _sql("ALTER TABLE checkpoint_writes ADD COLUMN tenant_id integer")     # something in the way: the step fails at its third table
    with pytest.raises(Exception, match="integer"):
        db.secure_checkpoints(DB(tmp_path / "x.sqlite").pool, db.db_schema())
    assert _sql("SELECT table_name FROM information_schema.columns WHERE table_schema = %s AND column_name = 'tenant_id' "
                "AND table_name = ANY(%s)", (db.db_schema(), list(CHECKPOINT_TABLES))) == [("checkpoint_writes",)]   # nothing of it stayed
    assert _state("checkpoints") == (False, False, None) and _state("checkpoint_blobs") == (False, False, None)
    # The application starts all the same, says so in its log and in the preflight report, and the note can be finished.
    a = _space(tmp_path, "alpha")
    assert "could not be put under row-level security" in caplog.text
    line = next(c for c in preflight.run(a)["checks"] if c["check"] == "Tenant isolation")
    assert line["level"] == "red" and all(t in line["detail"] for t in CHECKPOINT_TABLES)
    assert a.review(ea, "approve", reviewer="lead@x.test")["status"] == "finalized"
    # Once the cause is gone, the next start secures them.
    _sql("ALTER TABLE checkpoint_writes DROP COLUMN tenant_id")
    db.close_pools()
    a = _space(tmp_path, "alpha")
    line = next(c for c in preflight.run(a)["checks"] if c["check"] == "Tenant isolation")
    assert line["level"] == "green" and "checkpoint_migrations" in line["detail"], line
    assert _state("checkpoints") == (True, True, RLS_MARK) and _sql("SELECT count(*) FROM checkpoints", tenant=UNASSIGNED)[0][0] == 1


@postgres
def test_the_preflight_report_names_a_table_the_database_does_not_isolate(tmp_path):
    ws = _space(tmp_path, "alpha")
    _sql("CREATE TABLE stray (id text, tenant_id text)")
    line = next(c for c in preflight.run(ws)["checks"] if c["check"] == "Tenant isolation")
    assert line["level"] == "red" and "stray" in line["detail"] and "checkpoints" not in line["detail"]
    report = db.rls_report(ws.conn.pool, ws.conn.schema)
    assert report["open"] == ["stray"] and report["shared"] == ["checkpoint_migrations"]
    assert {"encounters", "events", *CHECKPOINT_TABLES} <= set(report["secured"])


def test_without_postgresql_the_preflight_report_says_what_keeps_tenants_apart(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    shutil.copytree(ROOT / "artifacts/models/synthetic-v1", tmp_path / "models/synthetic-v1")
    ws = Workspace(tmp_path, default_model="synthetic-v1", db_url="")
    line = next(c for c in preflight.run(ws)["checks"] if c["check"] == "Tenant isolation")
    assert (line["level"], ws.conn.kind) == ("amber", "sqlite") and "only the folder" in line["detail"]
