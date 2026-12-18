"""Milestone 1, PR 4: the India desk, US claims, Cases, QA and market setting stay inside the signed-in tenant."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from codingict import api, tpa_api


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MULTI_TENANT", "1")
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    (tmp_path / "models").mkdir()
    api.ws.cache_clear()
    yield TestClient(api.app)
    api.ws.cache_clear()


A = {"x-user-email": "desk@alpha.example"}
B = {"x-user-email": "desk@beta.example"}


def test_signed_out_requests_are_refused(client):
    assert client.get("/tpa/claims").status_code == 401
    assert client.get("/rcm/claims").status_code == 401
    assert client.get("/ingest/cases").status_code == 401


def test_us_claims_stay_in_their_tenant(client):
    from codingict import rcm_api
    sd = client.get("/rcm/synthetic-details", headers=A).json()
    assert sd
    # Create directly in alpha's store through the same request-scoped helper the endpoints use.
    from codingict import tenant as tenancy
    tok = tenancy.current.set("alpha-example")
    try:
        st = rcm_api.store()
        made = st.create("desk@alpha.example", {**rcm_api.SYNTHETIC, "service_date": "2026-12-01"},
                         {"diagnoses": ["E11.9"], "em_code": "99213", "encounter_id": None})
    finally:
        tenancy.current.reset(tok)
    assert [x["id"] for x in client.get("/rcm/claims", headers=A).json()] == [made["id"]]
    assert client.get("/rcm/claims", headers=B).json() == []
    assert client.get(f"/rcm/claims/{made['id']}", headers=B).status_code == 404


def test_india_desk_stays_in_its_tenant(client):
    from codingict import tenant as tenancy
    from codingict.e2e import load_policy
    tok = tenancy.current.set("alpha-example")
    try:
        k = tpa_api.claims().request("hospital:demo", "Synthetic Patient", "Demo Hospital (fictional)",
                                     load_policy("demo-policy-1"), "demo-policy-1", "synthetic", 1000.0, 1)
    finally:
        tenancy.current.reset(tok)
    assert [x["id"] for x in client.get("/tpa/claims", headers=A).json()] == [k["id"]]
    assert client.get("/tpa/claims", headers=B).json() == []
    assert client.get(f"/tpa/claims/{k['id']}", headers=B).status_code == 404
    assert client.post(f"/tpa/claims/{k['id']}/approve", headers=B, json={"amount": 1000, "note": "x"}).status_code == 404


def test_market_setting_is_per_tenant(client):
    assert client.post("/market", headers=A, json={"market": "IN"}).status_code == 200
    assert client.get("/market", headers=A).json()["market"] == "IN"
    assert client.get("/market", headers=B).json()["market"] != "IN"


def test_alert_worker_visits_each_tenant_desk(client, tmp_path):
    from codingict import tenant as tenancy
    from codingict.e2e import load_policy
    for t in ("alpha-example", "beta-example"):
        tok = tenancy.current.set(t)
        try:
            tpa_api.claims().request("hospital:demo", "P", "Demo Hospital (fictional)", load_policy("demo-policy-1"),
                                     "demo-policy-1", "synthetic", 10.0, 1)
        finally:
            tenancy.current.reset(tok)
    roots = {p.name for p in tpa_api._desk_roots()}
    assert {"alpha-example", "beta-example"} <= roots


def test_cases_and_qa_stay_in_their_tenant(client):
    note = ("Patient: Synthetic Person\nHospital ID: DEMO77777\nAdmission date: 2026-11-12\n"
            "Assessment: type 2 diabetes. Plan: continue metformin.").encode()
    r = client.post("/ingest/document?filename=note.txt&assemble=true", headers=A, content=note)
    assert r.status_code == 200, r.text
    assert len(client.get("/ingest/cases", headers=A).json()) == 1
    assert client.get("/ingest/cases", headers=B).json() == []
    assert client.get("/qa/items", headers=B).json() in ([], {"items": []})


def test_market_choice_closes_the_other_markets_claim_endpoints(client):
    assert client.get("/tpa/claims", headers=A).status_code == 200
    assert client.get("/rcm/claims", headers=A).status_code == 200            # no market chosen: both open
    client.post("/market", headers=A, json={"market": "US"})
    r = client.get("/tpa/claims", headers=A)
    assert r.status_code == 403 and "India claims are off" in r.json()["detail"]
    assert client.post("/tpa/claims", headers=A, json={}).status_code == 403
    assert client.get("/rcm/claims", headers=A).status_code == 200
    assert client.get("/tpa/claims", headers=B).status_code == 200            # another tenant is unaffected
    client.post("/market", headers=A, json={"market": "IN"})
    assert client.get("/rcm/claims", headers=A).status_code == 403
    assert client.get("/tpa/claims", headers=A).status_code == 200
    assert client.get("/rcm", headers=A).status_code in (403, 404)           # the bare prefix is covered too
