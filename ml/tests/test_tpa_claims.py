import json
from pathlib import Path

import pytest

from codingict.tpa import ClaimError, Claims

ROOT = Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / "data/policies/demo-policy-1.json").read_text())
BILL = (ROOT / "data/demo/bills/bill_1.txt").read_text()
DESK, DOCTOR = "desk@tpa.example", "hospital@example.test"


@pytest.fixture()
def c(tmp_path):
    return Claims(tmp_path / "tpa.sqlite")


def _new(c, estimate=30000.0):
    return c.request(DOCTOR, "Demo Patient 1", "Demo Hospital (fictional)", POLICY, "demo-policy-1",
                     "type 2 diabetes with hypertension", estimate, 3)


def test_full_cashless_path_with_enhancement_and_capped_settlement(c):
    k = _new(c)
    k = c.approve(k["id"], DESK, 30000)
    with pytest.raises(ClaimError):
        c.enhance(k["id"], DOCTOR, 25000, "longer stay")          # must be above what is approved
    k = c.enhance(k["id"], DOCTOR, 45000, "one extra day in the ward")
    k = c.approve(k["id"], DESK, 40000)
    k = c.discharge(k["id"], DOCTOR, BILL)
    assert k["state"] == "discharged"
    assert k["proposed_settlement"] == min(k["policy_estimate"]["payable"], 40000)
    k = c.settle(k["id"], DESK, k["proposed_settlement"])
    assert k["state"] == "settled"
    kinds = [e["kind"] for e in k["events"]]
    assert kinds == ["PreauthRequested", "PreauthApproved", "EnhancementRequested", "EnhancementApproved", "FinalBillSubmitted", "Settled"]


def test_shortfall_is_shown_when_policy_would_pay_more_than_approved(c):
    k = c.approve(_new(c)["id"], DESK, 10000)
    k = c.discharge(k["id"], DOCTOR, BILL)
    assert k["proposed_settlement"] == 10000 and k["discharge_notes"]


def test_people_and_amount_rules(c):
    k = _new(c)
    with pytest.raises(ClaimError):
        c.approve(k["id"], DOCTOR, 30000)                         # the requester cannot approve
    with pytest.raises(ClaimError):
        c.approve(k["id"], DESK, POLICY["sum_insured"] + 1)       # above the sum insured left
    k = c.approve(k["id"], DESK, 30000)
    k = c.discharge(k["id"], DOCTOR, BILL)
    with pytest.raises(ClaimError):
        c.settle(k["id"], DESK, 30000.01)                         # above the approved amount
    with pytest.raises(ClaimError):
        c.settle(k["id"], DESK, 1000)                             # differs from the proposal without a note
    assert c.settle(k["id"], DESK, 1000, "partial pending documents")["settled_amount"] == 1000
    with pytest.raises(ClaimError):
        c.deny(k["id"], DESK, "late", "clause 4")                 # already settled


def test_query_and_denial_need_words(c):
    k = _new(c)
    with pytest.raises(ClaimError):
        c.query(k["id"], DESK, " ")
    k = c.query(k["id"], DESK, "Please send the admission notes.")
    assert k["state"] == "query"
    with pytest.raises(ClaimError):
        c.deny(k["id"], DESK, "not covered", "")
    assert c.deny(k["id"], DESK, "cosmetic procedure", "Demo schedule exclusion 2")["state"] == "denied"


def test_api_round_trip(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from codingict import api, tpa_api
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path); api.ws.cache_clear(); tpa_api._claims.cache_clear()
    cl = TestClient(api.app)
    r = cl.post("/tpa/claims", json={"patient": "P", "hospital": "H", "policy_id": "demo-policy-1", "diagnosis": "dx",
                                     "estimate": 20000}, headers={"x-user-email": DOCTOR})
    assert r.status_code == 200
    cid = r.json()["id"]
    assert cl.post(f"/tpa/claims/{cid}/approve", json={"amount": 20000}, headers={"x-user-email": "hospital:h"}).status_code == 409
    assert cl.post(f"/tpa/claims/{cid}/approve", json={"amount": 20000}, headers={"x-user-email": DESK}).json()["state"] == "approved"
    assert cl.get("/tpa/claims").json()[0]["id"] == cid
    assert cl.post("/tpa/claims", json={"patient": "P", "hospital": "H", "policy_id": "nope", "diagnosis": "dx",
                                        "estimate": 1}).status_code == 404
    api.ws.cache_clear(); tpa_api._claims.cache_clear()
