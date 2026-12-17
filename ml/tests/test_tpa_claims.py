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
    with pytest.raises(ClaimError):
        c.settle(k["id"], DESK, k["proposed_settlement"])                # claim file incomplete
    for d in k["documents"]["missing"]:
        k = c.add_document(k["id"], DOCTOR, d, f"{d}.pdf")
    k = c.settle(k["id"], DESK, k["proposed_settlement"])
    assert k["state"] == "settled"
    kinds = [e["kind"] for e in k["events"] if e["kind"] != "DocumentReceived"]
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


# ---------------------------------------------------------------- IRDAI clocks and waiting periods
from codingict.tpa import clocks as clk
from codingict.tpa.eligibility import check as eligibility

PED = json.loads((ROOT / "data/policies/demo-policy-ped.json").read_text())


def test_clock_statuses_from_events():
    t0 = 1_000_000.0
    ev = [{"at": t0, "kind": "PreauthRequested"}]
    assert clk.clocks(ev, t0 + 10 * 60)[0]["status"] == "running"
    assert clk.clocks(ev, t0 + 50 * 60)[0]["status"] == "due_soon"
    assert clk.clocks(ev, t0 + 61 * 60)[0]["status"] == "overdue"
    ev2 = ev + [{"at": t0 + 20 * 60, "kind": "QueryRaised"}, {"at": t0 + 55 * 60, "kind": "PreauthApproved"}]
    c = clk.clocks(ev2, t0 + 5 * 3600)
    assert c[0]["status"] == "met" and c[0]["minutes_used"] == 55.0      # a query does not stop the clock
    ev3 = ev2 + [{"at": t0 + 9000, "kind": "FinalBillSubmitted"}, {"at": t0 + 9000 + 4 * 3600, "kind": "Settled"}]
    d = clk.clocks(ev3, t0 + 99999)[1]
    assert d["clock"] == "discharge" and d["status"] == "breached" and d["limit_minutes"] == 180
    s = clk.summary([clk.clocks(ev3, t0 + 99999)])
    assert s["decided"] == 2 and s["on_time"] == 1 and s["breached"] == 1 and s["on_time_pct"] == 50.0


def test_claim_carries_running_clock_and_desk_summary(c):
    k = _new(c)
    assert k["clock"]["clock"] == "preauth" and k["clock"]["status"] == "running"
    c.now = lambda: k["created"] + 2 * 3600
    assert c.get(k["id"])["clock"]["status"] == "overdue"
    assert c.list()[0]["clock"]["status"] == "overdue"
    k = c.approve(k["id"], DESK, 30000)
    assert k["clock"] is None and k["clocks"][0]["status"] == "breached"
    assert c.timeliness()["breached"] == 1


def test_waiting_periods_reported_and_override_needs_a_note(c):
    e = eligibility(PED, "primary osteoarthritis right knee, planned knee replacement", admission="2026-12-01")
    rules = {f["rule"]: f["status"] for f in e["findings"]}
    assert rules["Joint replacement, 24 months"] == "not_served"
    assert rules["pre-existing disease: osteoarthritis"] == "not_served"
    assert rules["30-day initial wait"] == "served" and e["blocking"]
    assert not eligibility(PED, "dengue fever", admission="2026-12-01")["blocking"]
    assert eligibility({**PED, "policy_start": None}, "osteoarthritis", admission="2026-12-01")["needs_start_date"]
    k = c.request(DOCTOR, "Demo Patient 2", "Demo Hospital (fictional)", PED, "demo-policy-ped",
                  "osteoarthritis knee, total knee replacement", 250000, 4, admission_date="2026-12-01")
    assert k["eligibility"]["blocking"]
    with pytest.raises(ClaimError):
        c.approve(k["id"], DESK, 200000)
    assert c.approve(k["id"], DESK, 200000, "condition not declared and not present before the policy; see records")["state"] == "approved"


def test_claim_file_checklist_letter_and_reminder(c):
    k = _new(c)
    assert k["documents"]["route"] == "cashless" and not k["documents"]["complete"]
    assert "discharge_summary" in k["documents"]["missing"]
    for d in ("claim_form", "id_proof", "preauth_letter", "final_bill"):
        k = c.add_document(k["id"], DOCTOR, d, f"{d}.pdf")
    with pytest.raises(ClaimError):
        c.add_document(k["id"], DOCTOR, "selfie", "x.jpg")
    r = c.request_documents(k["id"], DESK)
    assert r["letter"]["missing"] == ["discharge_summary", "pharmacy_bills", "investigation_reports"]
    assert "Discharge summary" in r["letter"]["text"]
    assert c.reminders_due() == []
    base = c.now()
    c.now = lambda: base + 8 * 86400
    due = c.reminders_due()
    assert due and due[0]["missing"] == ["discharge_summary", "pharmacy_bills", "investigation_reports"]
    for d in due[0]["missing"]:
        k = c.add_document(k["id"], DOCTOR, d, f"{d}.pdf")
    assert k["documents"]["complete"] and c.reminders_due() == []
    with pytest.raises(ClaimError):
        c.request_documents(k["id"], DESK)


def test_reimbursement_claim_from_bills_to_settlement(c):
    patient = "patient:demo patient 3"
    k = c.reimburse(patient, "Demo Patient 3", "Non-network Hospital (fictional)", POLICY, "demo-policy-1",
                    "type 2 diabetes with hypertension", BILL, 3)
    assert k["route"] == "reimbursement" and k["state"] == "discharged"
    assert k["clock"] is None and k["clocks"] == []                       # no IRDAI hour limit on this route
    assert k["proposed_settlement"] == min(k["policy_estimate"]["payable"], k["sum_insured_left"])
    assert "bank_details" in k["documents"]["missing"] and "preauth_letter" not in k["documents"]["missing"]
    with pytest.raises(ClaimError):
        c.approve(k["id"], DESK, 1000)
    k = c.query(k["id"], DESK, "Please send the pharmacy bills")
    k = c.discharge(k["id"], patient, BILL, 3)                             # resubmitted after the query
    assert k["state"] == "discharged"
    for d in k["documents"]["missing"]:
        k = c.add_document(k["id"], patient, d, f"{d}.pdf")
    with pytest.raises(ClaimError):
        c.settle(k["id"], patient, k["proposed_settlement"])               # the patient cannot settle their own claim
    k = c.settle(k["id"], DESK, k["proposed_settlement"])
    assert k["state"] == "settled" and k["settled_amount"] > 0
    kinds = [e["kind"] for e in k["events"] if e["kind"] != "DocumentReceived"]
    assert kinds == ["ReimbursementSubmitted", "QueryRaised", "FinalBillSubmitted", "Settled"]


def test_reimbursement_within_waiting_period_needs_a_reason_to_pay(c):
    k = c.reimburse("patient:p4", "Demo Patient 4", "Demo Hospital (fictional)", PED, "demo-policy-ped",
                    "osteoarthritis knee, total knee replacement", BILL, 3, admission_date="2026-12-01")
    assert k["eligibility"]["blocking"] and any("waiting period" in n for n in k["discharge_notes"])
    for d in k["documents"]["missing"]:
        k = c.add_document(k["id"], "patient:p4", d, f"{d}.pdf")
    with pytest.raises(ClaimError):
        c.settle(k["id"], DESK, k["proposed_settlement"], "")
    assert c.settle(k["id"], DESK, 0, "excluded: pre-existing disease waiting period, schedule 5.3")["settled_amount"] == 0
