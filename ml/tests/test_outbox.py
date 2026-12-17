from test_pipeline import pipe  # noqa: F401
import json

import pytest

from codingict.outbox import NotApproved, Outbox, ReplayGuard, run_once, sign, verify
from codingict.outbox.sign import HEADER

CLAIM = {"encounter_id": "enc-1", "icd10": [{"code": "E11.9"}], "em": {"code": "99213"}, "source": "coder"}
URL = "https://billing.example.test/claims"
SECRET = "test-secret-not-real"


class Receiver:
    """Idempotent receiver: books a claim once per Idempotency-Key, and checks the signature."""

    def __init__(self, script=None):
        self.booked, self.calls, self.script, self.guard = {}, 0, list(script or []), ReplayGuard()

    def __call__(self, url, body, headers):
        self.calls += 1
        ok, why = verify(SECRET, body, headers[HEADER], now=int(headers[HEADER].split(",")[0][2:]), guard=None)
        assert ok, why
        step = self.script.pop(0) if self.script else 200
        if step == "crash_after_booking":           # receiver booked it, then the connection dropped
            self.booked.setdefault(headers["Idempotency-Key"], json.loads(body))
            raise TimeoutError("connection dropped")
        if isinstance(step, Exception):
            raise step
        if 200 <= step < 300:
            self.booked.setdefault(headers["Idempotency-Key"], json.loads(body))
        return step


@pytest.fixture()
def box(tmp_path):
    return Outbox(tmp_path / "outbox.sqlite")


def test_O1_crash_mid_send_still_books_exactly_once(box, tmp_path):
    box.enqueue(CLAIM, URL, "human", now=0)
    # worker takes the row, then dies before recording the result: the row stays "sending" with a lease
    taken = box.claim_due(now=1, lease=60)
    assert len(taken) == 1 and box.list()[0]["state"] == "sending"
    assert box.claim_due(now=30) == []                 # lease still running: nobody else sends it
    box2 = Outbox(tmp_path / "outbox.sqlite")          # a fresh process after the crash
    rx = Receiver()
    run_once(box2, SECRET, send=rx, now=100)           # lease expired at 61, so the row is taken again
    assert box2.list()[0]["state"] == "acknowledged" and len(rx.booked) == 1


def test_O2_timeout_after_booking_and_duplicates_end_consistent(box):
    m = box.enqueue(CLAIM, URL, "human", now=0)
    assert box.enqueue(CLAIM, URL, "human", now=1)["duplicate"] is True     # same claim twice: one row
    rx = Receiver(["crash_after_booking", 503, 200])
    t = 0
    for _ in range(10):
        run_once(box, SECRET, send=rx, now=t)
        t += 4000
    assert box.get(m["id"])["state"] == "acknowledged"
    assert rx.calls == 3 and len(rx.booked) == 1       # three attempts, booked once


def test_rejected_content_goes_to_dead_letter_and_can_be_requeued(box):
    m = box.enqueue(CLAIM, URL, "human", now=0)
    run_once(box, SECRET, send=Receiver([422]), now=1)
    assert box.get(m["id"])["state"] == "dead"
    box.requeue(m["id"], now=2)
    run_once(box, SECRET, send=Receiver([200]), now=3)
    assert box.get(m["id"])["state"] == "acknowledged"
    with pytest.raises(ValueError):
        box.requeue(m["id"])


def test_retries_give_up_after_max_attempts(box):
    m = box.enqueue(CLAIM, URL, "human", now=0)
    rx = Receiver([500] * 20)
    t = 0
    for _ in range(20):
        run_once(box, SECRET, send=rx, now=t, max_attempts=3)
        t += 10_000
    assert box.get(m["id"])["state"] == "dead" and rx.calls == 3


def test_O3_tampered_or_replayed_payload_fails():
    body = b'{"a":1}'
    h = sign(SECRET, body, ts=1000)
    g = ReplayGuard()
    assert verify(SECRET, body, h, now=1010, guard=g) == (True, "ok")
    assert verify(SECRET, body, h, now=1011, guard=g)[1] == "replayed request"
    assert verify(SECRET, b'{"a":2}', h, now=1010)[1] == "signature does not match"
    assert verify("other", body, h, now=1010)[0] is False
    assert verify(SECRET, body, h, now=1000 + 301)[1] == "timestamp outside the allowed window"
    assert verify(SECRET, body, "garbage", now=1000)[0] is False


def test_O4_model_output_alone_cannot_create_a_message(box):
    for approval in ("", "model", "router_score_0.99"):
        with pytest.raises(NotApproved):
            box.enqueue(CLAIM, URL, approval)
    with pytest.raises(NotApproved):
        box.enqueue({"encounter_id": "x", "icd10": []}, URL, "human")
    with pytest.raises(ValueError):
        box.enqueue(CLAIM, "http://billing.example.test/plain", "human")


def test_nothing_is_sent_without_a_signing_secret(box):
    box.enqueue(CLAIM, URL, "human", now=0)
    rx = Receiver()
    assert "skipped" in run_once(box, "", send=rx, now=1) and rx.calls == 0


def test_send_endpoint_needs_a_finalized_claim_and_a_target(pipe, tmp_path, monkeypatch):  # noqa: F811
    from fastapi.testclient import TestClient
    from codingict import api, outbox_api
    from test_pipeline import _workspace
    p, encs = pipe
    _workspace(p, tmp_path)
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path); monkeypatch.setattr(api, "DEFAULT_MODEL", "test")
    monkeypatch.delenv("MULTI_TENANT", raising=False); monkeypatch.delenv("BILLING_WEBHOOK_URL", raising=False)
    api.ws.cache_clear(); outbox_api._box.cache_clear()
    c, H = TestClient(api.app), {"x-user-email": "c@x.com"}
    eid = c.post("/encounters", json={"text": encs[0].text}, headers=H).json()["encounter_id"]
    if c.get(f"/encounters/{eid}").json()["status"] != "finalized":
        assert c.post(f"/encounters/{eid}/send", headers=H).status_code == 409      # not finalized yet
        c.post(f"/encounters/{eid}/review", json={"action": "approve"}, headers=H)
    assert c.post(f"/encounters/{eid}/send", headers=H).status_code == 409          # no target configured
    monkeypatch.setenv("BILLING_WEBHOOK_URL", URL)
    r = c.post(f"/encounters/{eid}/send", headers=H).json()
    assert r["state"] == "pending" and r["approval"] in {"human", "rules_and_router"}
    assert c.post(f"/encounters/{eid}/send", headers=H).json()["duplicate"] is True
    assert any(e["event_type"] == "ClaimQueuedForBilling" for e in c.get(f"/encounters/{eid}/audit").json())
    assert c.get("/outbox").json()["counts"] == {"pending": 1}
    api.ws.cache_clear(); outbox_api._box.cache_clear()


def test_background_worker_starts_only_with_interval_and_secret(monkeypatch):
    from codingict import outbox_api
    started = []
    monkeypatch.setattr(outbox_api.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: started.append(kw)})())
    monkeypatch.delenv("OUTBOX_WORKER_SECONDS", raising=False); monkeypatch.setenv("OUTBOX_SIGNING_SECRET", "s")
    outbox_api._start_worker(); assert not started
    monkeypatch.setenv("OUTBOX_WORKER_SECONDS", "30"); monkeypatch.delenv("OUTBOX_SIGNING_SECRET")
    outbox_api._start_worker(); assert not started
    monkeypatch.setenv("OUTBOX_SIGNING_SECRET", "s")
    outbox_api._start_worker(); assert len(started) == 1 and started[0]["args"] == (30.0,)
