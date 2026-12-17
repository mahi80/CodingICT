from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codingict import api
from test_pipeline import pipe, _workspace  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
NOTE = ("CHIEF COMPLAINT: follow-up\nHPI: 58-year-old male with type 2 diabetes mellitus, stable.\n"
        "ASSESSMENT AND PLAN:\n1. Type 2 diabetes mellitus without complications - continue metformin. Recheck in 3 months.")
H = {"x-user-email": "coder@x.com"}


@pytest.fixture()
def client(pipe, tmp_path, monkeypatch):  # noqa: F811
    p, _ = pipe
    _workspace(p, tmp_path)
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "DEFAULT_MODEL", "test")
    monkeypatch.delenv("MULTI_TENANT", raising=False)
    api.ws.cache_clear()
    yield TestClient(api.app)
    api.ws.cache_clear()


def _body():
    return {"text": NOTE, "date_of_service": "2027-01-15", "policy_id": "demo-policy-1",
            "bill_text": (ROOT / "data/demo/bills/bill_1.txt").read_text()}


def test_policy_catalogue_lists_the_synthetic_demo_policy(client):
    ps = client.get("/policies").json()
    assert any(p["id"] == "demo-policy-1" and p["synthetic"] for p in ps)


def test_run_then_resume_reaches_an_estimate_with_no_retyping(client):
    r = client.post("/e2e/run", json=_body(), headers=H)
    assert r.status_code == 200, r.text
    out = r.json()
    eid = out["encounter_id"]
    if out["stage"] == "needs_coder":                        # the system was not sure: it stops, with a reason
        assert out["estimate"] is None and out["steps"][0]["status"] == "needs_coder"
        assert client.get(f"/e2e/{eid}").json()["stage"] == "needs_coder"
        a = client.post(f"/encounters/{eid}/review", json={"action": "approve"}, headers=H)
        assert a.status_code == 200, a.text
        out = client.get(f"/e2e/{eid}").json()               # same context, nothing re-sent
    assert out["stage"] == "complete"
    names = {s["step"]: s for s in out["steps"]}
    assert names["coding"]["status"] == "done" and names["bill"]["status"] == "done"
    assert names["eligibility"]["status"] == "not_configured"      # honest: no real payer check exists here
    assert out["estimate"]["estimate"] is True and out["estimate"]["totals"]
    assert out["claim_links"]["fhir"].endswith("/claim/fhir")
    assert names["billing"]["status"] == "not_configured"


def test_without_a_bill_the_claim_still_completes_and_estimate_is_skipped(client):
    body = {"text": NOTE, "date_of_service": "2027-01-15"}
    out = client.post("/e2e/run", json=body, headers=H).json()
    eid = out["encounter_id"]
    if out["stage"] == "needs_coder":
        client.post(f"/encounters/{eid}/review", json={"action": "approve"}, headers=H)
        out = client.get(f"/e2e/{eid}").json()
    assert out["stage"] == "complete" and out["estimate"] is None
    assert {s["step"]: s["status"] for s in out["steps"]}["bill"] == "skipped"


def test_bad_policy_id_is_rejected_and_unknown_is_404(client):
    b = {"text": NOTE}
    assert client.post("/e2e/run", json={**b, "policy_id": "../etc/passwd"}, headers=H).status_code == 422
    assert client.post("/e2e/run", json={**b, "policy_id": "nope"}, headers=H).status_code == 404
    assert client.get("/e2e/enc-doesnotexist").status_code == 404


def test_completed_run_queues_the_claim_once_when_billing_is_configured(client, monkeypatch):
    from codingict import outbox_api
    outbox_api._box.cache_clear()
    monkeypatch.setenv("BILLING_WEBHOOK_URL", "https://billing.example.test/claims")
    out = client.post("/e2e/run", json={"text": NOTE}, headers=H).json()
    eid = out["encounter_id"]
    if out["stage"] == "needs_coder":
        client.post(f"/encounters/{eid}/review", json={"action": "approve"}, headers=H)
        out = client.get(f"/e2e/{eid}").json()
    step = {s["step"]: s for s in out["steps"]}["billing"]
    assert step["status"] == "queued"
    again = client.get(f"/e2e/{eid}").json()                      # checking again does not queue a second copy
    assert {s["step"]: s for s in again["steps"]}["billing"]["message_id"] == step["message_id"]
    assert client.get("/outbox").json()["counts"] == {"pending": 1}
    outbox_api._box.cache_clear()
