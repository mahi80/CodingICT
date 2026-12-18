"""The case registry and the document readings keep their tenant in a column called `tenant`, and every query of
theirs filters on it. On PostgreSQL the database now enforces the same: row-level security on that column, with the
store's tenant named on every connection it uses. The first tests run on either database; the rest need PostgreSQL."""
from __future__ import annotations

import os

import pytest

from codingict import db
from codingict.case_registry import CaseRegistry, CaseRegistryError
from codingict.db import DB, RLS_POLICY, rls_mark
from codingict.ingest.extractions import ExtractionStore

APP = os.environ.get("DATABASE_URL")
postgres = pytest.mark.skipif(not APP, reason="needs PostgreSQL (DATABASE_URL)")
TABLES = ("canonical_cases", "case_links", "case_events", "extractions", "extraction_events")


def _case(reg: CaseRegistry, **kw) -> dict:
    return reg.create("a@x", market="IN", payer="Demo TPA", product="demo-policy-1", service_date="2026-12-01",
                      setting="inpatient", organisation={"id": "demo-hospital", "kind": "hospital", "name": "Demo Hospital"}, **kw)


def _reading(sha: str) -> dict:
    return {"file": {"sha256": sha}, "text": "SYNTHETIC", "class": {}, "record": {"total": 100}, "layout": {"engine": "basic"},
            "route": "auto", "reasons": []}


def _two(tmp_path):
    """Two tenants in one store (one schema on PostgreSQL, one file on SQLite), each with a case, a link and a reading."""
    path = tmp_path / "shared.sqlite"
    out = {}
    for name in ("alpha", "beta"):
        reg, store = CaseRegistry(path, name), ExtractionStore(tmp_path / "readings.sqlite", name)
        case = _case(reg)
        reg.link(case["case_id"], "us_claim", "us-1", f"{name}@x")
        store.record(_reading(name[0] * 64), "note.txt", f"{name}@x")
        out[name] = (reg, store, case["case_id"])
    return out


def test_a_case_id_another_tenant_holds_is_refused_in_the_same_words(tmp_path):
    two = _two(tmp_path)
    (a, _, taken), (b, _, own) = two["alpha"], two["beta"]
    with pytest.raises(CaseRegistryError, match="already exists"):
        _case(b, case_id=taken)                     # on PostgreSQL beta cannot see alpha's case; the key still says no
    with pytest.raises(CaseRegistryError, match="already exists"):
        _case(b, case_id=own)
    assert [c["case_id"] for c in b.list()] == [own] and [c["case_id"] for c in a.list()] == [taken]


def test_each_tenant_reads_its_own_cases_and_readings(tmp_path):
    two = _two(tmp_path)
    (a, sa, ca), (b, sb, cb) = two["alpha"], two["beta"]
    assert a.case_of("us_claim", "us-1") == ca and b.case_of("us_claim", "us-1") == cb and ca != cb
    assert [e["kind"] for e in a.get(ca)["events"]] == ["created", "linked"]
    assert sa.summary("a" * 64)["current"]["text"] == "SYNTHETIC" and sb.summary("b" * 64)["current"]["text"] == "SYNTHETIC"
    with pytest.raises(LookupError):
        sa.summary("b" * 64)
    with pytest.raises(LookupError):
        sb.summary("a" * 64)
    with pytest.raises(LookupError):
        b.get(ca)
    again = CaseRegistry(tmp_path / "shared.sqlite", "alpha")          # a second registry of the same tenant: same cases
    assert [c["case_id"] for c in again.list()] == [ca]


# ------------------------------------------------------------------------------------------------ PostgreSQL
def _sql(sql: str, params: tuple | None = None, tenant: str | None = None):
    import psycopg
    with psycopg.connect(APP, autocommit=True) as c:
        c.execute(f'SET search_path TO "{db.db_schema()}"')
        if tenant is not None:
            c.execute("SELECT set_config('app.tenant', %s, false)", (tenant,))
        cur = c.execute(sql, params)
        return cur.fetchall() if cur.description else []


@postgres
def test_the_database_itself_keeps_the_tenants_apart(tmp_path):
    """Asked directly, with no store and no filter in the query, the database gives each tenant its own rows only."""
    _two(tmp_path)
    for table in TABLES:
        assert _sql(f"SELECT count(*) FROM {table}")[0][0] == 0, table                     # no tenant named: nothing
        for name in ("alpha", "beta"):
            seen = _sql(f"SELECT DISTINCT tenant FROM {table}", tenant=name)
            assert seen == [(name,)], (table, name, seen)
        state = _sql("SELECT c.relrowsecurity, c.relforcerowsecurity, obj_description(p.oid, 'pg_policy') FROM pg_class c "
                     "JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_policy p ON p.polrelid = c.oid AND p.polname = %s "
                     "WHERE n.nspname = %s AND c.relname = %s", (RLS_POLICY, db.db_schema(), table))
        assert state == [(True, True, rls_mark("tenant"))] and rls_mark("tenant") != rls_mark(), table
    import psycopg
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):  # alpha cannot write beta's rows
        _sql("INSERT INTO case_links (tenant, source, source_id, case_id, linked_by, linked_at) VALUES ('beta', 'us_claim', 'x', 'c', 'a@x', 1)",
             tenant="alpha")
    with pytest.raises(psycopg.errors.InsufficientPrivilege, match="row-level security"):  # nor hand its own to beta
        _sql("UPDATE canonical_cases SET tenant = 'beta'", tenant="alpha")
    assert _sql("UPDATE extractions SET actor = 'x' WHERE tenant = 'beta' RETURNING 1", tenant="alpha") == []
    assert _sql("DELETE FROM extraction_events WHERE tenant = 'beta' RETURNING 1", tenant="alpha") == []
    assert _sql("SELECT count(*) FROM extraction_events", tenant="beta")[0][0] == 1


@postgres
def test_a_store_names_its_own_tenant_whatever_the_request_says(tmp_path):
    """The registry of alpha, used while the request context says another tenant (a background job, an admin page),
    still reads and writes alpha: its connections name the tenant it was made for."""
    from codingict import tenant as tenancy
    reg = CaseRegistry(tmp_path / "r.sqlite", "alpha")
    token = tenancy.current.set("beta")
    try:
        made = _case(reg)
        assert [c["case_id"] for c in reg.list()] == [made["case_id"]]
        assert CaseRegistry(tmp_path / "r.sqlite", "beta").list() == []
        seen = DB(tmp_path / "r.sqlite").execute("SELECT count(*) FROM canonical_cases").fetchone()[0]
        assert seen == 0                                    # a plain connection in this request is beta's: none of alpha's
    finally:
        tenancy.current.reset(token)
    assert _sql("SELECT tenant FROM canonical_cases", tenant="alpha") == [("alpha",)]


@postgres
def test_tables_made_before_this_are_secured_with_their_rows_in_place(tmp_path):
    """The hosted database already holds these tables, without row-level security. The first store to start secures
    them; every row stays where it was and stays readable by its tenant."""
    _sql(f'CREATE SCHEMA IF NOT EXISTS "{db.db_schema()}"')
    for sql in (
            "create table canonical_cases (case_id text primary key, tenant text not null, body text not null, created_by text not null,"
            " created_at double precision not null)",
            "create table case_links (tenant text not null, source text not null, source_id text not null, case_id text not null,"
            " linked_by text not null, linked_at double precision not null, primary key (tenant, source, source_id))",
            "create table case_events (id bigserial primary key, tenant text not null, case_id text not null, at double precision not null,"
            " actor text not null, kind text not null, body text)",
            "create table extractions (tenant text not null, sha256 text not null, version integer not null, id text not null,"
            " created double precision not null, actor text not null, body text, erased double precision, primary key (tenant, sha256, version))",
            "create table extraction_events (id bigserial primary key, tenant text not null, sha256 text not null, at double precision not null,"
            " actor text not null, kind text not null, body text)"):
        _sql(sql)
    body = ('{"case_id": "%s", "tenant": "%s", "market": "IN", "country": "IN", "payer": "p", "product": "q", "service_date": "2026-12-01", '
            '"setting": "inpatient", "organisation": {"id": "h", "kind": "hospital", "name": null}, "patient_ref": null, "metadata": {}}')
    for name in ("default", "beta"):
        _sql("INSERT INTO canonical_cases VALUES (%s, %s, %s, 'a@x', 1.5)", (f"case-{name}", name, body % (f"case-{name}", name)))
        _sql("INSERT INTO case_events (tenant, case_id, at, actor, kind, body) VALUES (%s, %s, 1.5, 'a@x', 'created', '{}')", (name, f"case-{name}"))
        _sql("INSERT INTO extractions VALUES (%s, %s, 1, 'ext-1', 1.5, 'a@x', %s, NULL)", (name, name[0] * 64, '{"text": "SYNTHETIC", "corrections": []}'))
    assert _sql("SELECT count(*) FROM canonical_cases")[0][0] == 2                         # open to anyone, as it was

    mine = CaseRegistry(tmp_path / "r.sqlite", "default")
    assert [c["case_id"] for c in mine.list()] == ["case-default"] and [e["kind"] for e in mine.get("case-default")["events"]] == ["created"]
    assert [c["case_id"] for c in CaseRegistry(tmp_path / "r.sqlite", "beta").list()] == ["case-beta"]
    assert ExtractionStore(tmp_path / "e.sqlite", "beta").summary("b" * 64)["current"]["text"] == "SYNTHETIC"
    for table in ("canonical_cases", "case_events", "extractions"):
        assert _sql(f"SELECT count(*) FROM {table}")[0][0] == 0 and _sql(f"SELECT count(*) FROM {table}", tenant="beta")[0][0] == 1, table
    assert _sql("SELECT last_value FROM case_events_id_seq")[0][0] == 2                    # nothing was rewritten or renumbered


@postgres
def test_a_store_checks_its_tables_once_for_each_process(tmp_path, monkeypatch):
    calls = []
    real = db.apply_rls
    monkeypatch.setattr(db, "apply_rls", lambda *a, **k: calls.append(a[2]) or real(*a, **k))
    for _ in range(3):
        CaseRegistry(tmp_path / "r.sqlite", "alpha").list()
        ExtractionStore(tmp_path / "e.sqlite", "alpha").corrections()
    assert calls == [["canonical_cases", "case_links", "case_events"], ["extractions", "extraction_events"]]
    assert real(DB(tmp_path / "x.sqlite").pool, db.db_schema(), ["canonical_cases", "extractions"], column="tenant") == []    # secured: nothing to do
    with pytest.raises(ValueError):
        db.apply_rls(DB(tmp_path / "x.sqlite").pool, db.db_schema(), ["canonical_cases"], column="tenant; DROP TABLE users")


@postgres
def test_the_flow_saver_names_its_workspaces_tenant_on_every_connection(tmp_path):
    """LangGraph's saver takes connections from the pool itself. Each one it is lent names the tenant of the workspace
    the saver belongs to, also when two workspaces take turns on the same connections."""
    import shutil
    from pathlib import Path

    from codingict.graph import Workspace
    models = Path(__file__).resolve().parents[2] / "artifacts/models/synthetic-v1"
    spaces = {}
    for name in ("alpha", "beta"):
        root = tmp_path / "tenants" / name
        shutil.copytree(models, root / "models/synthetic-v1")
        spaces[name] = Workspace(root, default_model="synthetic-v1", tenant=name)
    for _ in range(3):
        for name, ws in spaces.items():
            with ws.saver.conn.connection() as conn:
                assert conn.execute("SELECT current_setting('app.tenant', true) AS t").fetchone()["t"] == name
    done = spaces["alpha"].submit("SYNTHETIC. 58 year old with type 2 diabetes mellitus and hypertension, here for follow up.",
                                  "autonomous-coding", None, "coder@x.test", None, "2026-12-01")
    assert spaces["alpha"].view(done["encounter_id"]) is not None and spaces["beta"].view(done["encounter_id"]) is None
