"""Per-workspace stores on the shared database layer: QA audits, the billing outbox, TPA alert records and intake
cases. They use PostgreSQL when DATABASE_URL is set and a SQLite file otherwise. The first tests run on whichever
database the suite runs on; the rest need PostgreSQL (the CI job `ml-postgres`)."""
from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from codingict import db
from codingict.db import DB, tenant_of
from codingict.ingest.assemble import Cases
from codingict.outbox.outbox import Outbox
from codingict.qa import QA
from codingict.tpa.alerts import Sent

APP = os.environ.get("DATABASE_URL")
postgres = pytest.mark.skipif(not APP, reason="needs PostgreSQL (DATABASE_URL)")
TARGET = "https://billing.example/claims"


def _claim(i: int) -> dict:
    return {"encounter_id": f"enc-{i}", "icd10": [{"code": "I10"}], "em": {"code": "99213"}}


class FakeWS:
    """Finished encounters for the QA draw: three auto-coded, three finished by a coder."""

    def encounters(self, status=None, queue=None, limit=200):
        return [{"encounter_id": f"e{i}", "decision": "auto" if i < 3 else "review"} for i in range(6)]

    def view(self, eid):
        return {"text": "note", "claim": {"icd10": [{"code": "I10"}], "reviewer": "coder@x"}}


# ------------------------------------------------------------------------------------------------ either database

def test_a_transaction_is_all_or_nothing(tmp_path):
    d = DB(tmp_path / "t.sqlite")
    d.store_table("pairs", "id TEXT NOT NULL, n INTEGER, at REAL", key="id", unique=("n",))
    with d.transaction() as tx:
        tx.execute("INSERT INTO pairs (id, n, at) VALUES (?,?,?)", ("a", 1, 1.5))
        tx.execute("INSERT INTO pairs (id, n, at) VALUES (?,?,?)", ("b", 2, 2.5))
    with pytest.raises(Exception, match="(?i)unique|duplicate"), d.transaction() as tx:
        tx.execute("INSERT INTO pairs (id, n, at) VALUES (?,?,?)", ("c", 3, 3.5))
        tx.execute("INSERT INTO pairs (id, n, at) VALUES (?,?,?)", ("d", 1, 4.5))       # n=1 is taken: both go
    assert [r[0] for r in d.execute("SELECT id FROM pairs ORDER BY id")] == ["a", "b"]
    assert d.execute("UPDATE pairs SET n = n + 10 WHERE id = ?", ("a",)).rowcount == 1
    assert d.execute("UPDATE pairs SET at = 0 WHERE id = ?", ("nobody",)).rowcount == 0
    with d.transaction() as tx:                                                         # reads see the block's writes
        tx.lock("pairs")
        tx.execute("DELETE FROM pairs WHERE id = ?", ("b",))
        assert tx.execute("SELECT COUNT(*) FROM pairs").fetchone()[0] == 1
    assert tenant_of(tmp_path / "tenants" / "acme") == "acme" and tenant_of(tmp_path) == "default"


def test_the_outbox_makes_one_message_per_claim_and_target(tmp_path):
    o = Outbox(tmp_path / "outbox.sqlite")
    first = o.enqueue(_claim(1), TARGET, "human", now=1797000000.123456)
    again = o.enqueue(_claim(1), TARGET, "human")
    assert first["duplicate"] is False and again["duplicate"] is True and again["id"] == first["id"]
    assert first["created"] == 1797000000.123456                      # a time keeps its fractions of a second
    assert o.enqueue(_claim(1), "https://other.example/x", "human")["duplicate"] is False
    assert o.counts() == {"pending": 2}
    taken = o.claim_due(now=1797000100.0)
    assert len(taken) == 1 and taken[0][0] == first["id"] and o.claim_due(now=1797000100.0) == []
    o.mark(first["id"], "dead", 1797000200.0, status=500, error="receiver down")
    assert o.requeue(first["id"])["state"] == "pending"
    with pytest.raises(ValueError, match="only a dead message"):
        o.requeue(first["id"])


def test_a_qa_item_is_audited_once(tmp_path):
    q, ws = QA(tmp_path), FakeWS()
    drawn = q.draw(ws, pct=100, seed=1)
    assert drawn["drawn"] == 6 and q.draw(ws, pct=100, seed=1)["drawn"] == 0            # nothing is drawn twice
    out = q.audit(ws, "e0", "auditor@x", ["I10"])
    assert out["agreed"] is True
    with pytest.raises(ValueError, match="already been audited"):
        q.audit(ws, "e0", "auditor2@x", ["I10", "E11.9"])
    assert QA(tmp_path).report()["audited"] == 1 and (tmp_path / "qa_audits.jsonl").read_text().count("\n") == 1


def test_alert_records_and_intake_cases(tmp_path):
    s = Sent(tmp_path / "alerts.sqlite")
    assert s.has("claim-1:sla") is False
    s.mark("claim-1:sla", ["lead@x"])
    s.mark("claim-1:sla", ["lead@x"])
    assert Sent(tmp_path / "alerts.sqlite").has("claim-1:sla") is True
    c = Cases(tmp_path / "cases.sqlite")
    a = c.attach({"sha256": "a" * 64, "filename": "discharge.pdf", "type": "discharge_summary"},
                 {"name": "Asha Rao", "name_key": "asha rao", "hospital_id": "H1"})
    b = c.attach({"sha256": "b" * 64, "filename": "bill.pdf", "type": "bill"}, {"name": "Someone Else", "name_key": "someone else"})
    assert a["new"] and b["new"] and a["case"]["id"] != b["case"]["id"]
    moved = c.move(b["case"]["id"], "b" * 64, a["case"]["id"])
    assert len(moved["documents"]) == 2 and Cases(tmp_path / "cases.sqlite").get(b["case"]["id"])["documents"] == []
    with pytest.raises(LookupError):
        c.move(b["case"]["id"], "b" * 64, a["case"]["id"])                              # nothing left to move


# ------------------------------------------------------------------------------------------------ PostgreSQL

def _sql(sql: str, params: tuple = (), tenant: str | None = None):
    import psycopg
    with psycopg.connect(APP, autocommit=True) as c:
        c.execute(f'SET search_path TO "{db.db_schema()}"')
        if tenant is not None:
            c.execute("SELECT set_config('app.tenant', %s, false)", (tenant,))
        cur = c.execute(sql, params)
        return cur.fetchall() if cur.description else []


@postgres
def test_the_stores_are_in_postgresql_and_write_no_file(tmp_path):
    o, q, s, c = Outbox(tmp_path / "outbox.sqlite"), QA(tmp_path), Sent(tmp_path / "alerts.sqlite"), Cases(tmp_path / "cases.sqlite")
    assert {o.db.kind, q.db.kind, s.db.kind, c.db.kind} == {"postgres"}
    o.enqueue(_claim(1), TARGET, "human")
    q.draw(FakeWS(), pct=100, seed=1)
    s.mark("k", ["a@x"])
    c.attach({"sha256": "a" * 64, "filename": "f.pdf", "type": "bill"}, {"name": "A", "name_key": "a"})
    assert not list(tmp_path.glob("*.sqlite*"))
    for table, n in (("billing_outbox", 1), ("qa_items", 6), ("tpa_alerts_sent", 1), ("intake_cases", 1)):
        assert _sql(f"SELECT COUNT(*) FROM {table}", tenant="default")[0][0] == n
    types = dict(_sql("SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = %s "
                      "AND table_name = 'billing_outbox'", (db.db_schema(),)))
    assert types["next_at"] == "double precision" and types["tenant_id"] == "text"


@postgres
def test_each_tenant_sees_only_its_own_rows(tmp_path):
    a, b = tmp_path / "tenants" / "alpha", tmp_path / "tenants" / "beta"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    oa, ob = Outbox(a / "outbox.sqlite"), Outbox(b / "outbox.sqlite")
    ma = oa.enqueue(_claim(1), TARGET, "human")
    mb = ob.enqueue(_claim(1), TARGET, "human")                       # the same claim and target, another tenant
    assert mb["duplicate"] is False and ma["id"] != mb["id"]
    assert oa.counts() == {"pending": 1} and [m["id"] for m in ob.list()] == [mb["id"]]
    assert oa.get(mb["id"]) is None                                   # another tenant's id finds nothing
    assert ob.claim_due(now=9e9)[0][0] == mb["id"] and oa.counts() == {"pending": 1}
    Sent(a / "alerts.sqlite").mark("k", ["x@a"])
    assert Sent(b / "alerts.sqlite").has("k") is False
    # The database enforces it, not the store's SQL: a connection with no tenant, or another one, sees nothing.
    assert _sql("SELECT COUNT(*) FROM billing_outbox")[0][0] == 0
    assert _sql("SELECT COUNT(*) FROM billing_outbox", tenant="alpha")[0][0] == 1
    assert _sql("UPDATE billing_outbox SET state = 'dead' RETURNING id", tenant="gamma") == []
    import psycopg
    with pytest.raises(psycopg.errors.InsufficientPrivilege):         # nor write a row for someone else
        _sql("INSERT INTO tpa_alerts_sent (key, at, recipients, tenant_id) VALUES ('z', 1, '', 'beta')", tenant="alpha")


@postgres
def test_a_workspaces_sqlite_files_are_carried_over_once(tmp_path, monkeypatch):
    monkeypatch.delenv("DATABASE_URL")                                # the workspace starts on files
    o = Outbox(tmp_path / "outbox.sqlite")
    sent = [o.enqueue(_claim(i), TARGET, "human", now=1797000000.5 + i)["id"] for i in range(3)]
    o.mark(sent[0], "dead", 1797000010.0, status=500, error="down")
    QA(tmp_path).draw(FakeWS(), pct=100, seed=1)
    QA(tmp_path).audit(FakeWS(), "e0", "auditor@x", ["I10"])
    Sent(tmp_path / "alerts.sqlite").mark("claim-1:sla", ["lead@x"])
    case = Cases(tmp_path / "cases.sqlite").attach({"sha256": "a" * 64, "filename": "f.pdf", "type": "bill"},
                                                   {"name": "Asha Rao", "name_key": "asha rao"})["case"]
    assert {p.name for p in tmp_path.glob("*.sqlite")} == {"outbox.sqlite", "qa.sqlite", "alerts.sqlite", "cases.sqlite"}

    monkeypatch.setenv("DATABASE_URL", APP)                           # PostgreSQL is switched on
    o2 = Outbox(tmp_path / "outbox.sqlite")
    assert o2.db.kind == "postgres" and o2.counts() == {"pending": 2, "dead": 1}
    assert o2.get(sent[0])["last_error"] == "down" and o2.get(sent[1])["created"] == 1797000001.5
    assert o2.enqueue(_claim(1), TARGET, "human")["duplicate"] is True           # the carried-over key still dedupes
    q2 = QA(tmp_path)
    assert q2.report()["audited"] == 1 and len(q2.items()) == 6
    assert Sent(tmp_path / "alerts.sqlite").has("claim-1:sla") is True
    assert Cases(tmp_path / "cases.sqlite").get(case["id"])["patient"] == "Asha Rao"
    done = dict(_sql("SELECT store, row_count FROM store_adoptions", tenant="default"))
    assert done == {"outbox": 3, "qa": 6, "tpa_alerts": 1, "intake_cases": 1}

    # Never twice: not from the same process, and not from a new one that has to ask the database.
    o2.enqueue(_claim(9), TARGET, "human")
    db._READY.clear()
    assert Outbox(tmp_path / "outbox.sqlite").counts() == {"pending": 3, "dead": 1}
    assert dict(_sql("SELECT store, row_count FROM store_adoptions", tenant="default"))["outbox"] == 3
    # The files still hold what they held, and nothing written since: they are read, never changed.
    monkeypatch.delenv("DATABASE_URL")
    old = Outbox(tmp_path / "outbox.sqlite")
    assert old.db.kind == "sqlite" and old.counts() == {"pending": 2, "dead": 1} and len(old.list()) == 3
    assert len(QA(tmp_path).items()) == 6 and Cases(tmp_path / "cases.sqlite").get(case["id"])["id"] == case["id"]


@postgres
def test_a_workspace_with_no_files_starts_empty_and_is_marked(tmp_path):
    assert Outbox(tmp_path / "outbox.sqlite").counts() == {}
    assert dict(_sql("SELECT store, row_count FROM store_adoptions", tenant="default")) == {"outbox": 0}


@postgres
def test_two_workers_never_take_the_same_message(tmp_path):
    o = Outbox(tmp_path / "outbox.sqlite")
    ids = {o.enqueue(_claim(i), TARGET, "human", now=100.0 + i)["id"] for i in range(40)}
    taken: list[str] = []
    errors: list[Exception] = []

    def work():
        try:
            mine = Outbox(tmp_path / "outbox.sqlite")
            for _ in range(8):
                taken.extend(r[0] for r in mine.claim_due(now=1000.0, limit=5))
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=work) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and len(taken) == 40 and set(taken) == ids        # every message once, none twice


@postgres
def test_the_same_claim_enqueued_at_the_same_moment_is_one_message(tmp_path):
    out: list[dict] = []

    def work():
        out.append(Outbox(tmp_path / "outbox.sqlite").enqueue(_claim(7), TARGET, "human"))
    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(out) == 8 and len({m["id"] for m in out}) == 1 and sum(not m["duplicate"] for m in out) == 1
    assert Outbox(tmp_path / "outbox.sqlite").counts() == {"pending": 1}


@postgres
def test_uploads_at_the_same_moment_join_one_intake_case(tmp_path):
    Path(tmp_path).mkdir(exist_ok=True)
    out: list[dict] = []

    def work(i: int):
        out.append(Cases(tmp_path / "cases.sqlite").attach(
            {"sha256": f"{i:064d}", "filename": f"page{i}.pdf", "type": "bill"},
            {"name": "Asha Rao", "name_key": "asha rao", "hospital_id": "H1"}))
    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(r["new"] for r in out) == 1                             # one case made, seven documents joined it
    only = Cases(tmp_path / "cases.sqlite")._all()
    assert len(only) == 1 and len(only[0]["documents"]) == 8
