"""The US claims store on the shared database layer. Every change is one transaction, a claim file has one sender, and
claim numbers and control numbers are never given twice. PostgreSQL when DATABASE_URL is set, a SQLite file otherwise:
the first tests run on whichever database the suite runs on; the rest need PostgreSQL (the CI job `ml-postgres`)."""
from __future__ import annotations

import copy
import json
import os
import sqlite3
import threading
import time

import pytest

from codingict import dashboard, db
from codingict.rcm import inquiry, sandbox, x12
from codingict.rcm.adapters import SandboxAdapter
from codingict.rcm.claims import STALE_SEND_SECONDS, TABLES, RcmError, UsClaims
from codingict.rcm_api import SYNTHETIC

APP = os.environ.get("DATABASE_URL")
postgres = pytest.mark.skipif(not APP, reason="needs PostgreSQL (DATABASE_URL)")
ENC = {"encounter_id": "enc-demo", "icd10": [{"code": "E11.9"}, {"code": "I10"}], "em": {"code": "99214"}, "source": "coder"}


def data(**kw):
    d = copy.deepcopy({k: v for k, v in SYNTHETIC.items()})
    d["service_date"] = time.strftime("%Y-%m-%d", time.gmtime(time.time() - 10 * 86400))
    d.update(kw)
    return d


@pytest.fixture()
def s(tmp_path):
    return UsClaims(tmp_path / "us_claims.sqlite")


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


def submitted(s: UsClaims) -> dict:
    return s.submit(s.create("coder@x", data(), ENC)["id"], "biller@x")


def answers_for(s: UsClaims, c: dict, scenario: str = "paid") -> dict:
    return sandbox.respond(s.file_text(c["files"][0]["id"]), scenario, 900001, "SBX00000001")


class Recorder:
    """A clearinghouse that takes a little while and remembers what it was sent."""

    def __init__(self, seconds: float = 0.0):
        self.sent, self.seconds, self._lock = [], seconds, threading.Lock()

    def send(self, text):
        with self._lock:
            self.sent.append(text)
        time.sleep(self.seconds)
        return []


# ------------------------------------------------------------------------------------------------ either database

def test_a_change_that_fails_part_way_leaves_nothing_behind(s, monkeypatch):
    c = s.create("coder@x", data(), ENC)
    before = s.get(c["id"])

    def disk_full(*a, **k):
        raise RuntimeError("disk full")
    monkeypatch.setattr(s, "_event", disk_full)          # submit writes the file and the claim first, then the event
    with pytest.raises(RuntimeError, match="disk full"):
        s.submit(c["id"], "biller@x")
    monkeypatch.undo()
    after = s.get(c["id"])
    assert after["state"] == "ready" and after["files"] == [] and not after.get("submissions") and s.outbox() == []
    assert after["events"] == before["events"]
    assert s.submit(c["id"], "biller@x")["submissions"][0]["control"] == 1      # the number it took was given back


def test_a_claim_submitted_by_several_people_at_once_goes_out_once(s):
    c = s.create("coder@x", data(), ENC)
    out, err = together(4, lambda i: s.submit(c["id"], f"biller{i}@x"))
    assert sum(o is not None for o in out) == 1
    refused = [e for e in err if e is not None]
    assert len(refused) == 3 and all(isinstance(e, RcmError) and "this one is submitted" in str(e) for e in refused)
    c = s.get(c["id"])
    assert len(c["submissions"]) == 1 and len(s.outbox()) == 1 and [f["kind"] for f in c["files"]] == ["837P"]
    assert [e["kind"] for e in c["events"]] == ["ClaimCreated", "Submitted"]


def test_a_remittance_arriving_several_times_at_once_is_paid_once(s):
    c = submitted(s)
    a = answers_for(s, c)
    s.receive(a["999"], "clearinghouse")
    s.receive(a["277CA"], "clearinghouse")
    out, err = together(4, lambda i: s.receive(a["835"], "clearinghouse"))
    assert err == [None] * 4 and sum(1 for o in out if not o.get("duplicate")) == 1
    paid = s.get(c["id"])
    assert paid["state"] == "paid" and [e["kind"] for e in paid["events"]].count("Remittance835") == 1
    assert paid["paid"] == paid["remittance"]["paid"] > 0
    assert [f["kind"] for f in paid["files"]].count("835") == 1


def test_a_response_that_fails_part_way_is_not_applied_and_can_be_received_again(s, monkeypatch):
    c = submitted(s)
    a = answers_for(s, c)
    s.receive(a["999"], "clearinghouse")
    s.receive(a["277CA"], "clearinghouse")
    real = s._event

    def lost_on_remittance(cid, kind, actor, body):
        if kind == "Remittance835":
            raise RuntimeError("connection lost")
        return real(cid, kind, actor, body)
    monkeypatch.setattr(s, "_event", lost_on_remittance)     # by now the 835 file and the payment are written
    with pytest.raises(RuntimeError, match="connection lost"):
        s.receive(a["835"], "clearinghouse")
    monkeypatch.undo()
    now = s.get(c["id"])
    assert now["state"] == "acknowledged" and not now.get("paid") and "835" not in {f["kind"] for f in now["files"]}
    out = s.receive(a["835"], "clearinghouse")
    assert out["applied"] == [c["id"]] and not out.get("duplicate") and s.get(c["id"])["state"] == "paid"
    assert s.receive(a["835"], "clearinghouse")["duplicate"] is True


def test_several_dispatchers_send_each_claim_once(s):
    ids = [submitted(s)["id"] for _ in range(3)]
    ch = Recorder(seconds=0.3)
    out, err = together(3, lambda i: s.dispatch(ch))
    assert err == [None] * 3 and len(ch.sent) == 3 and len(set(ch.sent)) == 3
    assert sum(o["sent"] for o in out) == 3
    assert [(m["status"], m["attempts"]) for m in s.outbox()] == [("sent", 1)] * 3
    assert all([e["kind"] for e in s.get(i)["events"]].count("SentToClearinghouse") == 1 for i in ids)


def test_a_send_that_was_interrupted_waits_for_a_person(s):
    c = submitted(s)
    mid = s.outbox("queued")[0]["id"]
    assert s._take(mid) is True and s._take(mid) is False      # a dispatcher takes it, then dies before any result
    ch = Recorder()
    assert s.dispatch(ch) == {"sent": 0, "retry": 0, "failed": 0, "unknown": 0, "skipped": 0} and ch.sent == []
    assert s.outbox()[0]["status"] == "sending"
    with pytest.raises(RcmError, match="being sent right now"):
        s.resolve_send(mid, "lead@x", "requeue", "checked the portal")
    base = s.now()
    s.now = lambda: base + STALE_SEND_SECONDS + 5
    assert s.dispatch(ch)["sent"] == 0 and ch.sent == []       # nobody knows if it went out: it is never resent unasked
    m = s.outbox()[0]
    assert m["status"] == "unknown" and m["attempts"] == 1 and "interrupted" in m["last_error"]
    last = s.get(c["id"])["events"][-1]
    assert last["kind"] == "SendOutcomeUnknown" and last["message"] == mid
    assert s.resolve_send(mid, "lead@x", "requeue", "it is not on the clearinghouse portal")["status"] == "queued"
    assert s.dispatch(ch)["sent"] == 1 and len(ch.sent) == 1


def test_claim_numbers_and_control_numbers_are_never_given_twice(s):
    out, err = together(6, lambda i: s.create(f"coder{i}@x", data(), ENC)["patient_control_number"])
    assert err == [None] * 6 and sorted(out) == [f"CI{n:08d}" for n in range(1, 7)]
    d = data()
    out, err = together(6, lambda i: s.check_eligibility("b@x", d["billing_provider"], d["subscriber"], d["payer"])["request"])
    assert err == [None] * 6
    controls = sorted(int(next(seg[13] for seg in x12.segments(r) if seg[0] == "ISA")) for r in out)
    assert controls == list(range(1, 7))
    assert submitted(s)["submissions"][0]["control"] == 7      # claims, eligibility and status share the one sequence


def test_an_answer_from_the_payer_does_not_undo_a_change_made_while_waiting(s, monkeypatch):
    c = submitted(s)
    real = inquiry.sandbox_277

    def payer_takes_a_while(req, scenario, control):
        s.set_sandbox_scenario(c["id"], "denied_necessity")    # the claim changes while the payer is being asked
        return real(req, scenario, control)
    monkeypatch.setattr(inquiry, "sandbox_277", payer_takes_a_while)
    after = s.status_inquiry(c["id"], "ar@x", "pending")
    assert after["sandbox_scenario"] == "denied_necessity" and after["last_status"]["statuses"][0]["group"] == "pending"


def test_events_and_files_keep_the_order_they_were_written_when_the_clock_stands_still(s):
    frozen = s.now()
    s.now = lambda: frozen
    c = s.create("coder@x", data(), ENC)
    s.update(c["id"], "coder@x", {"place_of_service": "22"})
    s.submit(c["id"], "biller@x")
    s.dispatch(SandboxAdapter(s))
    c = s.get(c["id"])
    assert [e["kind"] for e in c["events"]] == ["ClaimCreated", "ClaimEdited", "Submitted", "SentToClearinghouse",
                                                "Ack999", "Ack277CA", "Remittance835"]
    assert [f["kind"] for f in c["files"]] == ["837P", "999", "277CA", "835"]
    assert s.metrics()["days_to_payment_median"] == 0.0


def test_a_file_with_a_nul_character_is_refused_and_nothing_changes(s):
    c = submitted(s)
    a = answers_for(s, c)
    with pytest.raises(RcmError, match="NUL"):
        s.receive(a["999"] + "\x00", "clearinghouse")
    assert s.get(c["id"])["state"] == "submitted" and [f["kind"] for f in s.get(c["id"])["files"]] == ["837P"]
    assert s.receive(a["999"], "clearinghouse")["applied"] == [c["id"]]


def test_a_claims_file_written_by_the_previous_version_still_opens(tmp_path):
    """The tables as the store made them before it used the shared layer: on SQLite they are used as they are, on
    PostgreSQL they are carried over."""
    path = tmp_path / "us_claims.sqlite"
    body = {**data(), "id": "us-old0000001", "patient_control_number": "CI00000041", "created": 1796000000.25,
            "state": "ready", "issues": [], "frequency": "1", "total_charge": 150.0, "diagnoses": ["E11.9", "I10"],
            "filing_limit_days": 365, "filing_limit_source": "default",
            "lines": [{"code": "99214", "charge": 150.0, "units": 1, "pointers": [1, 2]}]}
    old = sqlite3.connect(str(path))
    old.execute("CREATE TABLE us_claims (id TEXT PRIMARY KEY, created REAL, state TEXT, pcn TEXT, body TEXT)")
    old.execute("CREATE TABLE us_events (id TEXT PRIMARY KEY, claim TEXT, at REAL, kind TEXT, actor TEXT, body TEXT)")
    old.execute("CREATE TABLE us_files (id TEXT PRIMARY KEY, claim TEXT, at REAL, direction TEXT, kind TEXT, text TEXT)")
    old.execute("""CREATE TABLE us_outbox (id TEXT PRIMARY KEY, claim TEXT, kind TEXT, payload TEXT, status TEXT,
                   attempts INTEGER, next_at REAL, last_error TEXT, created REAL, done_at REAL)""")
    old.execute("CREATE TABLE us_seq (name TEXT PRIMARY KEY, value INTEGER)")
    old.execute("CREATE TABLE us_inbound (sha256 TEXT PRIMARY KEY, at REAL, type TEXT, result TEXT)")
    old.execute("INSERT INTO us_claims VALUES (?,?,?,?,?)", (body["id"], body["created"], "ready", "CI00000041", json.dumps(body)))
    old.execute("INSERT INTO us_events VALUES (?,?,?,?,?,?)", ("ue-old1", body["id"], 1796000000.5, "ClaimCreated", "coder@x", "{}"))
    old.execute("INSERT INTO us_seq VALUES ('pcn', 41)")
    old.execute("INSERT INTO us_seq VALUES ('isa', 90)")
    old.commit()
    old.close()

    s = UsClaims(path)
    c = s.get("us-old0000001")
    assert c["created"] == 1796000000.25 and [e["kind"] for e in c["events"]] == ["ClaimCreated"]
    assert s.by_pcn("CI00000041")["id"] == c["id"]
    assert s.create("coder@x", data(), ENC)["patient_control_number"] == "CI00000042"
    assert s.submit(c["id"], "biller@x")["submissions"][0]["control"] == 91
    assert len(s.list()) == 2 and s.outbox()[0]["status"] == "queued"


def test_the_dashboard_counts_claims_whichever_database_holds_them(tmp_path):
    class WS:
        root = tmp_path
    assert dashboard.us_claims(WS())["claims"] == 0
    UsClaims(tmp_path / "us_claims.sqlite").create("coder@x", data(), ENC)
    assert dashboard.us_claims(WS())["claims"] == 1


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
def test_claims_are_in_postgresql_and_no_file_is_written(s, tmp_path):
    c = submitted(s)
    s.dispatch(SandboxAdapter(s))
    assert s.db.kind == "postgres" and s.get(c["id"])["state"] == "paid" and not list(tmp_path.glob("*.sqlite*"))
    counts = {t: _sql(f"SELECT COUNT(*) FROM {t}", tenant="default")[0][0] for t in TABLES}
    assert counts == {"us_claims": 1, "us_events": 6, "us_files": 4, "us_outbox": 1, "us_seq": 2, "us_inbound": 3}
    forced = dict(_sql("SELECT c.relname, c.relrowsecurity AND c.relforcerowsecurity FROM pg_class c "
                       "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s AND left(c.relname, 3) = 'us_' "
                       "AND c.relkind = 'r'", (db.db_schema(),)))
    assert forced == {t: True for t in TABLES}                 # the owner too is held to the tenant policy
    types = dict(_sql("SELECT table_name || '.' || column_name, data_type FROM information_schema.columns "
                      "WHERE table_schema = %s AND left(table_name, 3) = 'us_'", (db.db_schema(),)))
    assert {types[k] for k in ("us_claims.created", "us_events.at", "us_files.at", "us_outbox.next_at", "us_inbound.at")} \
        == {"double precision"}
    keys = _sql("SELECT tc.table_name, string_agg(kcu.column_name, ',' ORDER BY kcu.ordinal_position) "
                "FROM information_schema.table_constraints tc JOIN information_schema.key_column_usage kcu "
                "ON kcu.constraint_name = tc.constraint_name AND kcu.table_schema = tc.table_schema "
                "WHERE tc.table_schema = %s AND tc.constraint_type = 'PRIMARY KEY' AND left(tc.table_name, 3) = 'us_' "
                "GROUP BY tc.table_name", (db.db_schema(),))
    assert dict(keys) == {"us_claims": "tenant_id,id", "us_events": "tenant_id,id", "us_files": "tenant_id,id",
                          "us_outbox": "tenant_id,id", "us_seq": "tenant_id,name", "us_inbound": "tenant_id,sha256"}


@postgres
def test_one_workspace_never_sees_anothers_claims(tmp_path):
    import psycopg
    a, b = tmp_path / "tenants" / "alpha", tmp_path / "tenants" / "beta"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    sa, sb = UsClaims(a / "us_claims.sqlite"), UsClaims(b / "us_claims.sqlite")
    ca = submitted(sa)
    cb = sb.create("coder@b", data(), ENC)
    assert ca["patient_control_number"] == cb["patient_control_number"] == "CI00000001"   # each numbers its own
    assert [c["id"] for c in sa.list()] == [ca["id"]] and [c["id"] for c in sb.list()] == [cb["id"]]
    with pytest.raises(LookupError):
        sb.get(ca["id"])
    with pytest.raises(LookupError):
        sb.file_text(ca["files"][0]["id"])
    assert sb.outbox() == [] and len(sa.outbox()) == 1 and sb.metrics()["submitted"] == 0
    assert sb.dispatch(Recorder())["sent"] == 0 and sa.outbox()[0]["status"] == "queued"
    # The database enforces it, not the store's SQL: a connection with no tenant, or another one, sees nothing.
    assert _sql("SELECT COUNT(*) FROM us_claims")[0][0] == 0
    assert _sql("SELECT COUNT(*) FROM us_claims", tenant="alpha")[0][0] == 1
    assert _sql("UPDATE us_claims SET state = 'paid' RETURNING id", tenant="gamma") == []
    assert _sql("DELETE FROM us_files RETURNING id", tenant="beta") == []
    with pytest.raises(psycopg.errors.InsufficientPrivilege):   # nor write a row for someone else
        _sql("INSERT INTO us_seq (name, value, tenant_id) VALUES ('isa', 99, 'beta')", tenant="alpha")


@postgres
def test_the_claims_file_is_carried_over_once(tmp_path, monkeypatch):
    path = tmp_path / "us_claims.sqlite"
    monkeypatch.delenv("DATABASE_URL")                          # the workspace starts on a file
    old = UsClaims(path)
    paid = submitted(old)
    old.dispatch(SandboxAdapter(old))
    waiting = submitted(old)                                    # sent to nobody yet: still queued
    paid = old.get(paid["id"])
    remittance = old.file_text(next(f["id"] for f in paid["files"] if f["kind"] == "835"))
    assert old.db.kind == "sqlite" and paid["state"] == "paid"
    with sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True) as f:
        in_file = sum(f.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES)

    monkeypatch.setenv("DATABASE_URL", APP)                     # PostgreSQL is switched on
    s = UsClaims(path)
    assert s.db.kind == "postgres"
    assert s.get(paid["id"]) == paid and s.get(waiting["id"]) == old.get(waiting["id"])
    assert [c["id"] for c in s.list()] == [waiting["id"], paid["id"]]
    assert [m["status"] for m in s.outbox()] == ["sent", "queued"]
    assert s.file_text(waiting["files"][0]["id"]) == old.file_text(waiting["files"][0]["id"])
    assert s.receive(remittance, "clearinghouse")["duplicate"] is True          # a payment already applied stays applied once
    assert s.create("coder@x", data(), ENC)["patient_control_number"] == "CI00000003"       # the numbering goes on
    assert s.dispatch(SandboxAdapter(s))["sent"] == 1 and s.get(waiting["id"])["state"] == "paid"
    assert s.get(waiting["id"])["submissions"][0]["control"] == 2
    assert dict(_sql("SELECT store, row_count FROM store_adoptions", tenant="default")) == {"us_claims": in_file}

    # Never twice: not from the same process, and not from a new one that has to ask the database.
    db._READY.clear()
    assert len(UsClaims(path).list()) == 3
    assert dict(_sql("SELECT store, row_count FROM store_adoptions", tenant="default")) == {"us_claims": in_file}
    # The file still holds what it held and nothing written since: it is read, never changed.
    monkeypatch.delenv("DATABASE_URL")
    back = UsClaims(path)
    assert back.db.kind == "sqlite" and len(back.list()) == 2 and back.get(waiting["id"])["state"] == "submitted"


@postgres
def test_a_claims_file_that_cannot_be_read_stops_the_store_instead_of_starting_empty(tmp_path):
    path = tmp_path / "us_claims.sqlite"
    path.write_bytes(b"this is not a database")
    with pytest.raises(sqlite3.DatabaseError):
        UsClaims(path)
    assert _sql("SELECT COUNT(*) FROM store_adoptions", tenant="default")[0][0] == 0        # so it is tried again
