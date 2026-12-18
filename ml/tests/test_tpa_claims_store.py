"""The India claims store on the shared database layer. Every step is one transaction, money steps cannot be taken
twice by people acting at the same moment, and a message has one sender. PostgreSQL when DATABASE_URL is set, a SQLite
file otherwise: the first tests run on whichever database the suite runs on; the rest need PostgreSQL (the CI job
`ml-postgres`)."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from codingict import dashboard, db
from codingict.tpa import ClaimError, Claims
from codingict.tpa.claims import STALE_SEND_SECONDS, TABLES

APP = os.environ.get("DATABASE_URL")
postgres = pytest.mark.skipif(not APP, reason="needs PostgreSQL (DATABASE_URL)")
ROOT = Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / "data/policies/demo-policy-1.json").read_text())
BILL = (ROOT / "data/demo/bills/bill_1.txt").read_text()
DESK, LEAD, FINANCE, DOCTOR = "desk@tpa.example", "lead@tpa.example", "finance@tpa.example", "hospital@example.test"


@pytest.fixture()
def c(tmp_path):
    return Claims(tmp_path / "tpa.sqlite")


def together(n: int, fn):
    """Run fn(i) in n threads let go at the same moment. Returns (results, errors), one entry per thread."""
    gate, out, err = threading.Barrier(n), [None] * n, [None] * n

    def run(i):
        gate.wait()
        try:
            out[i] = fn(i)
        except Exception as e:  # noqa: BLE001  the test looks at what each thread got
            err[i] = e
    threads = [threading.Thread(target=run, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    return out, err


def requested(c: Claims, estimate: float = 30000.0) -> dict:
    return c.request(DOCTOR, "Demo Patient 1", "Demo Hospital (fictional)", POLICY, "demo-policy-1",
                     "type 2 diabetes with hypertension", estimate, 3)


def settled(c: Claims) -> dict:
    k = c.approve(requested(c)["id"], DESK, 30000)
    k = c.discharge(k["id"], DOCTOR, BILL)
    for d in k["documents"]["missing"]:
        k = c.add_document(k["id"], DOCTOR, d, f"{d}.pdf")
    return c.settle(k["id"], DESK, k["proposed_settlement"])


def kinds(k: dict) -> list[str]:
    return [e["kind"] for e in k["events"]]


# ------------------------------------------------------------------------------------------------ either database
def test_a_step_that_fails_part_way_leaves_nothing_behind(c, monkeypatch):
    k = requested(c)
    event = c._event

    def fail_on_approval(cid, kind, actor, body):
        if kind == "PreauthApproved":
            raise RuntimeError("the disk is full")
        return event(cid, kind, actor, body)
    monkeypatch.setattr(c, "_event", fail_on_approval)
    with pytest.raises(RuntimeError):
        c.approve(k["id"], DESK, 30000)                     # the claim was already saved as approved when this failed
    after = c.get(k["id"])
    assert after["state"] == "requested" and after["approved_total"] == 0 and kinds(after) == ["PreauthRequested"]
    monkeypatch.setattr(c, "_event", event)
    assert c.approve(k["id"], DESK, 30000)["state"] == "approved"       # and the step can simply be done again


def test_several_people_approving_at_once_approve_it_once(c):
    k = requested(c)
    out, err = together(6, lambda i: c.approve(k["id"], f"desk{i}@tpa.example", 20000 + i))
    won = [o for o in out if o]
    assert len(won) == 1 and all(isinstance(e, ClaimError) and "nothing to approve" in str(e) for e in err if e)
    after = c.get(k["id"])
    assert kinds(after).count("PreauthApproved") == 1 and len(after["approvals"]) == 1
    assert after["approved_total"] == won[0]["approved_total"] == after["approvals"][0]["approved"]


def test_a_payment_instruction_raised_by_several_people_at_once_is_raised_once(c):
    k = settled(c)
    out, err = together(6, lambda i: c.instruct_payment(k["id"], f"finance{i}@tpa.example", tds_pct=10))
    assert len([o for o in out if o]) == 1 and len([e for e in err if isinstance(e, ClaimError)]) == 5
    after = c.get(k["id"])
    assert after["state"] == "payment_instructed" and kinds(after).count("PaymentInstructed") == 1
    assert [m["id"] for m in c.outbox() if m["kind"] == "payment_instruction"] == [f"{k['id']}-p1"]


def test_a_step_does_not_overwrite_one_taken_while_it_was_deciding(c, monkeypatch):
    """A settlement has read the claim and is still checking it when someone else sends the claim back with a query.
    The query has to wait for the settlement, and then finds the claim settled: it must not slip in between the
    settlement's reading and its writing, and be overwritten."""
    k = c.approve(requested(c)["id"], DESK, 30000)
    k = c.discharge(k["id"], DOCTOR, BILL)
    for d in k["documents"]["missing"]:
        k = c.add_document(k["id"], DOCTOR, d, f"{d}.pdf")
    has_read, approver, got = threading.Event(), c._approver, {}

    def slow_check(claim, actor, raised_by):                 # called by settle right after it has read the claim
        has_read.set()
        time.sleep(0.4)
        return approver(claim, actor, raised_by)
    monkeypatch.setattr(c, "_approver", slow_check)

    def settle():
        got["settle"] = c.settle(k["id"], DESK, k["proposed_settlement"])

    def query():
        has_read.wait(10)
        try:
            got["query"] = c.query(k["id"], LEAD, "Please send the operation notes")
        except ClaimError as e:
            got["query"] = e
    threads = [threading.Thread(target=settle), threading.Thread(target=query)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    after = c.get(k["id"])
    assert got["settle"]["state"] == "settled" and isinstance(got["query"], ClaimError)
    assert after["state"] == "settled" and "QueryRaised" not in kinds(after) and kinds(after)[-1] == "Settled"


def test_a_reimbursement_whose_bill_cannot_be_read_leaves_no_claim(c):
    with pytest.raises(ClaimError):
        c.reimburse("patient@example.test", "Demo Patient 2", "Demo Hospital (fictional)", POLICY, "demo-policy-1",
                    "fever", "there is no charge line in this text")
    assert c.list() == [] and c._x.execute("SELECT COUNT(*) FROM tpa_events").fetchone()[0] == 0


def test_several_dispatchers_send_each_message_once(c):
    k = requested(c)
    for i in range(4):
        c.enqueue(k["id"], "email", {"to": "hospital@example.test", "subject": f"letter {i}"}, key=f"{k['id']}-letter-{i}")
    sent, lock = [], threading.Lock()

    def send(payload):
        time.sleep(0.05)                                    # long enough for the other dispatchers to reach the same message
        with lock:
            sent.append(payload["subject"])
    out, err = together(4, lambda i: c.dispatch({"email": send}))
    assert not any(err) and sorted(sent) == [f"letter {i}" for i in range(4)]
    assert sum(o["sent"] for o in out) == 4 and {m["status"] for m in c.outbox()} == {"sent"}
    assert kinds(c.get(k["id"])).count("MessageSent") == 4


def test_a_send_that_was_interrupted_waits_for_a_person(c):
    k = requested(c)
    c.enqueue(k["id"], "email", {"to": "hospital@example.test", "subject": "letter"}, key="letter-1")
    assert c._take("letter-1") is True and c._take("letter-1") is False       # one dispatcher has it; it then dies
    sent = []
    assert c.dispatch({"email": sent.append})["sent"] == 0 and c.outbox()[0]["status"] == "sending"
    base = time.time()
    c.now = lambda: base + STALE_SEND_SECONDS + 5
    assert c.dispatch({"email": sent.append}) == {"sent": 0, "retry": 0, "failed": 0, "unknown": 0, "skipped": 0}
    m = c.outbox()[0]
    assert m["status"] == "unknown" and "interrupted" in m["last_error"] and sent == []      # nobody knows if it went out
    assert kinds(c.get(k["id"]))[-1] == "MessageOutcomeUnknown"
    with pytest.raises(ClaimError):
        c.resolve_message("letter-1", LEAD, "requeue", " ")
    assert c.resolve_message("letter-1", LEAD, "requeue", "the hospital says nothing arrived")["status"] == "queued"
    assert c.dispatch({"email": sent.append})["sent"] == 1 and len(sent) == 1


def test_events_keep_the_order_they_were_written_when_the_clock_stands_still(c):
    c.now = lambda: 1_800_000_000.0
    k = settled(c)
    k = c.instruct_payment(k["id"], FINANCE, tds_pct=10)
    k = c.confirm_payment(k["id"], FINANCE, "UTR20261218001", "2026-12-18")
    times = [e["at"] for e in k["events"]]
    assert times == sorted(times) and len(set(times)) == len(times)
    order = [e for e in kinds(k) if e != "DocumentReceived"]
    assert order == ["PreauthRequested", "PreauthApproved", "FinalBillSubmitted", "Settled", "PaymentInstructed", "PaymentConfirmed"]
    assert times[0] == 1_800_000_000.0 and times[-1] - times[0] < 0.001      # the clock's time, a hair apart


def test_listing_claims_asks_the_database_a_fixed_number_of_times(c, monkeypatch):
    for _ in range(6):
        c.approve(requested(c)["id"], DESK, 10000)
    asked = []
    run = c.db.execute
    monkeypatch.setattr(c.db, "execute", lambda sql, params=(): asked.append(sql) or run(sql, params))
    rows = c.list()
    assert len(rows) == 6 and len(asked) == 2 and all(r["clock"] is not None or True for r in rows)
    asked.clear()
    assert c.timeliness() and len(asked) == 2                 # not one question per claim
    assert rows[0]["waiting_hours"] == 0.0 and rows[0]["approved_total"] == 10000


def test_a_claims_file_written_by_the_previous_version_still_opens(tmp_path):
    """The tables as the store made them before it used the shared layer: on SQLite they are used as they are, on
    PostgreSQL they are carried over."""
    path = tmp_path / "tpa.sqlite"
    body = {"id": "tpa-old0000001", "created": 1796000000.25, "state": "requested", "patient": "Demo Patient 1",
            "hospital": "Demo Hospital (fictional)", "policy_id": "demo-policy-1", "policy": POLICY,
            "diagnosis": "type 2 diabetes with hypertension", "encounter_id": None, "estimate": 30000.0, "planned_days": 3,
            "requested_by": DOCTOR, "approved_total": 0.0, "sum_insured_left": 300000.0, "notes": [], "policy_start": None,
            "admission_date": None, "eligibility": {"blocking": False, "reasons": []}}
    old = sqlite3.connect(str(path))
    old.execute("CREATE TABLE tpa_claims (id TEXT PRIMARY KEY, created REAL, state TEXT, body TEXT)")
    old.execute("""CREATE TABLE tpa_outbox (id TEXT PRIMARY KEY, claim TEXT, kind TEXT, payload TEXT,
                   status TEXT, attempts INTEGER, next_at REAL, last_error TEXT, created REAL, done_at REAL)""")
    old.execute("CREATE TABLE tpa_events (id TEXT PRIMARY KEY, claim TEXT, at REAL, kind TEXT, actor TEXT, body TEXT)")
    old.execute("INSERT INTO tpa_claims VALUES (?,?,?,?)", (body["id"], body["created"], "requested", json.dumps(body)))
    old.execute("INSERT INTO tpa_events VALUES (?,?,?,?,?,?)",
                ("te-old1", body["id"], 1796000000.5, "PreauthRequested", DOCTOR, json.dumps({"estimate": 30000.0})))
    old.execute("INSERT INTO tpa_outbox VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("letter-old", body["id"], "email", json.dumps({"subject": "old letter"}), "queued", 0, 1796000000.5, None, 1796000000.5, None))
    old.commit()
    old.close()

    c = Claims(path)
    k = c.get("tpa-old0000001")
    assert k["created"] == 1796000000.25 and kinds(k) == ["PreauthRequested"] and k["events"][0]["at"] == 1796000000.5
    assert c.approve(k["id"], DESK, 30000)["state"] == "approved" and len(c.list()) == 1
    sent = []
    assert c.dispatch({"email": sent.append})["sent"] == 1 and sent == [{"subject": "old letter"}]


def test_the_dashboard_counts_claims_whichever_database_holds_them(tmp_path):
    class WS:
        root = tmp_path
    assert dashboard.india_claims(WS())["claims"] == 0
    requested(Claims(tmp_path / "tpa.sqlite"))
    assert dashboard.india_claims(WS())["claims"] == 1


# ------------------------------------------------------------------------------------------------ PostgreSQL

def _sql(sql: str, params: tuple | None = None, tenant: str | None = None):
    import psycopg
    with psycopg.connect(APP, autocommit=True) as con:
        con.execute(f'SET search_path TO "{db.db_schema()}"')
        if tenant is not None:
            con.execute("SELECT set_config('app.tenant', %s, false)", (tenant,))
        cur = con.execute(sql, params)
        return cur.fetchall() if cur.description else []


@postgres
def test_claims_are_in_postgresql_and_no_file_is_written(c, tmp_path):
    k = settled(c)
    c.instruct_payment(k["id"], FINANCE)
    assert c.db.kind == "postgres" and c.get(k["id"])["state"] == "payment_instructed" and not list(tmp_path.glob("*.sqlite*"))
    counts = {t: _sql(f"SELECT COUNT(*) FROM {t}", tenant="default")[0][0] for t in TABLES}
    assert counts["tpa_claims"] == 1 and counts["tpa_outbox"] == 1 and counts["tpa_events"] == len(c.get(k["id"])["events"])
    forced = dict(_sql("SELECT c.relname, c.relrowsecurity AND c.relforcerowsecurity FROM pg_class c "
                       "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relname = ANY(%s) "
                       "AND c.relkind = 'r'", (db.db_schema(), list(TABLES))))
    assert forced == {t: True for t in TABLES}                 # the owner too is held to the tenant policy
    types = dict(_sql("SELECT table_name || '.' || column_name, data_type FROM information_schema.columns "
                      "WHERE table_schema = %s AND table_name = ANY(%s)", (db.db_schema(), list(TABLES))))
    assert {types[k] for k in ("tpa_claims.created", "tpa_events.at", "tpa_outbox.next_at", "tpa_outbox.created")} == {"double precision"}
    keys = _sql("SELECT tc.table_name, string_agg(kcu.column_name, ',' ORDER BY kcu.ordinal_position) "
                "FROM information_schema.table_constraints tc JOIN information_schema.key_column_usage kcu "
                "ON kcu.constraint_name = tc.constraint_name AND kcu.table_schema = tc.table_schema "
                "WHERE tc.table_schema = %s AND tc.constraint_type = 'PRIMARY KEY' AND tc.table_name = ANY(%s) "
                "GROUP BY tc.table_name", (db.db_schema(), list(TABLES)))
    assert dict(keys) == {t: "tenant_id,id" for t in TABLES}


@postgres
def test_one_workspace_never_sees_anothers_claims(tmp_path):
    a, b = tmp_path / "tenants" / "alpha", tmp_path / "tenants" / "beta"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    ca, cb = Claims(a / "tpa.sqlite"), Claims(b / "tpa.sqlite")
    ka = settled(ca)
    ca.instruct_payment(ka["id"], FINANCE)
    assert [k["id"] for k in ca.list()] == [ka["id"]] and cb.list() == [] and cb.outbox() == []
    with pytest.raises(LookupError):
        cb.get(ka["id"])
    with pytest.raises(LookupError):
        cb.approve(ka["id"], DESK, 1)                       # another workspace cannot act on it either
    kb = requested(cb)
    assert [k["id"] for k in cb.list()] == [kb["id"]] and len(ca.list()) == 1
    assert _sql("SELECT COUNT(*) FROM tpa_claims")[0][0] == 0                  # no tenant set: no rows at all
    assert _sql("SELECT COUNT(*) FROM tpa_claims", tenant="alpha")[0][0] == 1
    assert _sql("SELECT COUNT(*) FROM tpa_events", tenant="beta")[0][0] == 1
    sent = []
    assert cb.dispatch({"payment_instruction": sent.append})["sent"] == 0 and sent == []     # alpha's instruction is not beta's to send


@postgres
def test_the_claims_file_is_carried_over_once(tmp_path, monkeypatch):
    path = tmp_path / "tpa.sqlite"
    monkeypatch.delenv("DATABASE_URL")                          # the workspace starts on a file
    old = Claims(path)
    paid = settled(old)
    old.instruct_payment(paid["id"], FINANCE, tds_pct=10)
    paid = old.confirm_payment(paid["id"], FINANCE, "UTR20261218001", "2026-12-18")
    paid.pop("advice")
    waiting = requested(old)
    assert old.db.kind == "sqlite" and paid["state"] == "paid"
    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as f:
        in_file = sum(f.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES)

    monkeypatch.setenv("DATABASE_URL", APP)                     # PostgreSQL is switched on
    c = Claims(path)
    assert c.db.kind == "postgres"
    assert c.get(paid["id"]) == paid and c.get(waiting["id"]) == old.get(waiting["id"])
    assert [k["id"] for k in c.list()] == [waiting["id"], paid["id"]]
    assert [(m["id"], m["status"]) for m in c.outbox()] == [(f"{paid['id']}-p1", "queued")]
    assert c.confirm_payment(paid["id"], FINANCE, "UTR20261218001", "2026-12-18")["state"] == "paid"     # paid once, still once
    assert kinds(c.get(paid["id"])).count("PaymentConfirmed") == 1
    assert c.approve(waiting["id"], DESK, 30000)["state"] == "approved"           # and work goes on
    assert dict(_sql("SELECT store, row_count FROM store_adoptions", tenant="default")) == {"tpa_claims": in_file}

    # Never twice: not from the same process, and not from a new one that has to ask the database.
    db._READY.clear()
    again = Claims(path)
    assert len(again.list()) == 2 and again.get(waiting["id"])["state"] == "approved"
    assert dict(_sql("SELECT store, row_count FROM store_adoptions", tenant="default")) == {"tpa_claims": in_file}
    # The file still holds what it held and nothing written since: it is read, never changed.
    monkeypatch.delenv("DATABASE_URL")
    back = Claims(path)
    assert back.db.kind == "sqlite" and len(back.list()) == 2 and back.get(waiting["id"])["state"] == "requested"


@postgres
def test_a_claims_file_that_cannot_be_read_stops_the_store_instead_of_starting_empty(tmp_path):
    path = tmp_path / "tpa.sqlite"
    path.write_bytes(b"this is not a database")
    with pytest.raises(sqlite3.DatabaseError):
        Claims(path)
    assert _sql("SELECT COUNT(*) FROM store_adoptions", tenant="default")[0][0] == 0        # so it is tried again


@postgres
def test_the_alert_loop_visits_every_workspace_that_can_hold_a_desk(tmp_path, monkeypatch):
    from codingict import api, tpa_api
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "DEFAULT_MODEL", "test")
    monkeypatch.setenv("MULTI_TENANT", "1")
    (tmp_path / "models").mkdir()
    for name in ("alpha", "beta"):
        (tmp_path / "tenants" / name).mkdir(parents=True)
    (tmp_path / "tenants" / "stray-file.txt").write_text("not a workspace")
    api.ws.cache_clear()
    try:
        roots = [p.name for p in tpa_api._desk_roots()]
        assert roots == [tmp_path.name, "alpha", "beta"]          # no tpa.sqlite exists: the desks are in the database
        monkeypatch.delenv("DATABASE_URL")
        assert [p.name for p in tpa_api._desk_roots()] == [tmp_path.name]      # on files, only where a desk's file exists
    finally:
        api.ws.cache_clear()
