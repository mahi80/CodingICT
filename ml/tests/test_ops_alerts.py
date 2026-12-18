"""Operational alerting: raised once per open key, delivered by signed webhook and email, recorded tamper-evidently,
resolved by an admin; wired to assurance demotion, log tampering, undeliverable claims and failing workers."""
from __future__ import annotations

import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from codingict import api, ops_alerts
from codingict.assurance import AssuranceStore, run_once


def _sink():
    sent = []

    def post(url, body, headers):
        sent.append((url, json.loads(body), headers, body))
        return 200
    return sent, post


def test_raised_once_while_open_then_again_after_resolve(tmp_path, monkeypatch):
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://hooks.example/x")
    sent, post = _sink()
    a = ops_alerts.raise_alert(tmp_path, "k1", "critical", "T", "D", "test", post=post)
    assert a["open"] and a["delivery"] == {"webhook": 200} and len(sent) == 1
    b = ops_alerts.raise_alert(tmp_path, "k1", "critical", "T", "D", "test", post=post)
    assert b["repeat"] and b["count"] == 2 and len(sent) == 1  # no second message while open
    r = ops_alerts.resolve(tmp_path, "k1", "admin@x", "fixed the receiver")
    assert not r["open"] and r["resolved_by"] == "admin@x" and r["count"] == 2
    ops_alerts.raise_alert(tmp_path, "k1", "critical", "T", "D", "test", post=post)
    assert len(sent) == 2 and ops_alerts.state(tmp_path)["k1"]["open"]
    assert AssuranceStore(tmp_path, "alerts", "log.jsonl").verify()["entries"] == 4


def test_webhook_is_signed_and_slack_compatible(tmp_path, monkeypatch):
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://hooks.example/x")
    monkeypatch.setenv("ALERT_WEBHOOK_SECRET", "s3cret-for-tests")
    sent, post = _sink()
    ops_alerts.raise_alert(tmp_path, "k", "warning", "Title", "Detail", "src", post=post)
    _, payload, headers, body = sent[0]
    assert payload["text"].startswith("[CodingICT WARNING] Title: Detail")
    want = "sha256=" + hmac.new(b"s3cret-for-tests", body, hashlib.sha256).hexdigest()
    assert headers["X-CodingICT-Signature"] == want


def test_email_channel_and_failures_never_raise(tmp_path, monkeypatch):
    monkeypatch.delenv("ALERT_WEBHOOK_URL", raising=False)
    monkeypatch.setenv("SMTP_HOST", "smtp.example")
    monkeypatch.setenv("ALERT_FROM", "alerts@example")
    monkeypatch.setenv("ALERT_TO", "ops@example")
    mails = []
    a = ops_alerts.raise_alert(tmp_path, "m", "critical", "T", "D", "s", mailer=lambda m, c: mails.append(m))
    assert a["delivery"] == {"email": "sent"} and mails[0]["To"] == "ops@example"

    def boom(*a):
        raise OSError("down")
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://hooks.example/x")
    b = ops_alerts.raise_alert(tmp_path, "m2", "critical", "T", "D", "s", post=boom, mailer=boom)
    assert b["delivery"] == {"webhook": "failed: OSError", "email": "failed: OSError"}


def test_no_channel_is_recorded_not_an_error(tmp_path, monkeypatch):
    for v in ("ALERT_WEBHOOK_URL", "SMTP_HOST", "ALERT_FROM", "ALERT_TO"):
        monkeypatch.delenv(v, raising=False)
    a = ops_alerts.raise_alert(tmp_path, "n", "info", "T", "D", "s")
    assert "no channel configured" in a["delivery"]["note"]


NOTE = "ASSESSMENT: essential hypertension, stable. Denies chest pain."


class FakeWS:
    def __init__(self, root):
        self.root, self.tenant = root, "t"

    def encounters(self, status=None, queue=None, limit=200):
        return [{"encounter_id": "e2", "status": "finalized", "decision": "auto"}]

    def view(self, eid):
        codes = [{"code": "R07.9", "evidence": [{"start": 49, "end": 59, "text": "chest pain"}]}]
        return {"status": "finalized", "text": NOTE, "result": {"codes": codes, "llm": {"agree": True}},
                "claim": {"source": "autonomous", "icd10": [{"code": "R07.9"}], "em": None}}

    def audit(self, eid):
        return [{"event_type": "EncounterReceived", "payload": {"date_of_service": "2026-12-01"}}]


def test_assurance_demotion_raises_a_critical_alert_without_note_text(tmp_path, monkeypatch):
    for v in ("ALERT_WEBHOOK_URL", "SMTP_HOST"):
        monkeypatch.delenv(v, raising=False)
    assert run_once(FakeWS(tmp_path), "US")["demoted"] == ["R07"]
    a = ops_alerts.state(tmp_path)["assurance.demoted.R07"]
    assert a["severity"] == "critical" and a["open"]
    assert "chest pain" not in json.dumps(a).lower() and "Denies" not in json.dumps(a)


def test_an_altered_log_is_caught_and_alerted(tmp_path):
    s = AssuranceStore(tmp_path, "audit", "access.jsonl")
    s.append("access", {"actor": "a", "record": "r"})
    s.append("access", {"actor": "b", "record": "r"})
    lines = s.path.read_text().splitlines()
    lines[0] = lines[0].replace('"a"', '"z"')
    s.path.write_text("\n".join(lines) + "\n")
    assert ops_alerts.check_integrity(tmp_path) == ["audit/access.jsonl"]
    assert ops_alerts.state(tmp_path)["integrity.audit"]["severity"] == "critical"


def test_outbox_dead_letters_and_failing_workers_alert(tmp_path, monkeypatch):
    from codingict import outbox_api
    monkeypatch.setattr(api, "ws", lambda: FakeWS(tmp_path))
    monkeypatch.setattr(outbox_api, "run_once", lambda box, secret: {"acknowledged": 0, "retry": 0, "dead": 2})
    monkeypatch.setattr(outbox_api, "box", lambda: None)
    assert outbox_api._run_and_alert()["dead"] == 2
    a = ops_alerts.state(tmp_path)["outbox.dead"]
    assert a["severity"] == "warning" and "2 claim message(s)" in a["detail"]
    w = ops_alerts.worker_failed(tmp_path, "outbox", RuntimeError("secret patient text here"))
    assert "secret patient text" not in w["detail"] and "RuntimeError" in w["detail"]


def test_api_lists_and_resolves_alerts(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(api, "ws", lambda: FakeWS(tmp_path))
    ops_alerts.raise_alert(tmp_path, "x.y", "warning", "T", "D", "s")
    c = TestClient(api.app)
    r = c.get("/ops/alerts").json()
    assert r["open"] == 1 and r["alerts"][0]["key"] == "x.y" and set(r["channels"]) == {"webhook", "email"}
    assert c.post("/ops/alerts/resolve", json={"key": "x.y", "note": ""}).status_code == 422
    assert c.post("/ops/alerts/resolve", json={"key": "nope", "note": "n/a"}).status_code == 409
    assert c.post("/ops/alerts/resolve", json={"key": "x.y", "note": "fixed"}).json()["open"] is False
    assert c.get("/ops/alerts?open_only=true").json()["alerts"] == []
