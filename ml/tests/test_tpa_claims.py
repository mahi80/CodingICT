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
    assert k["eligibility"]["blocking"] and any("Not eligible" in n for n in k["discharge_notes"])
    for d in k["documents"]["missing"]:
        k = c.add_document(k["id"], "patient:p4", d, f"{d}.pdf")
    with pytest.raises(ClaimError):
        c.settle(k["id"], DESK, k["proposed_settlement"], "")
    assert c.settle(k["id"], DESK, 0, "excluded: pre-existing disease waiting period, schedule 5.3")["settled_amount"] == 0


def _settled(c):
    k = _new(c)
    k = c.approve(k["id"], DESK, 30000)
    k = c.discharge(k["id"], DOCTOR, BILL)
    for d in k["documents"]["missing"]:
        k = c.add_document(k["id"], DOCTOR, d, f"{d}.pdf")
    return c.settle(k["id"], DESK, k["proposed_settlement"])


def test_approval_limit_assignment_and_ageing(c):
    k = _new(c, 150000)
    with pytest.raises(ClaimError):
        c.approve(k["id"], DESK, 120000, limit=100000)                    # above the desk limit
    k = c.assign(k["id"], "lead@tpa.example", "Lead@TPA.example")
    assert k["assigned_to"] == "lead@tpa.example"
    base = c.now()
    c.now = lambda: base + 5 * 3600
    row = c.list()[0]
    assert row["assigned_to"] == "lead@tpa.example" and row["waiting_hours"] >= 5
    assert c.approve(k["id"], "lead@tpa.example", 120000, limit=None)["state"] == "approved"


def test_payment_tds_advice_and_reconciliation(c):
    k = _settled(c)
    with pytest.raises(ClaimError):
        c.instruct_payment(k["id"], DESK, 10)                          # settler cannot also release the payment
    i = c.instruct_payment(k["id"], "finance@tpa.example", 10)
    assert i["state"] == "payment_instructed" and i["payment"]["tds"] == round(k["settled_amount"] * 0.10, 2)
    with pytest.raises(ClaimError):
        c.instruct_payment(k["id"], "finance@tpa.example", 10)         # one open instruction at a time: no double payment
    with pytest.raises(ClaimError):
        c.confirm_payment(k["id"], "bank@tpa.example", "x", "2026-12-18")
    with pytest.raises(ClaimError):
        c.confirm_payment(k["id"], "bank@tpa.example", "UTR123456789", "2026-12-18", amount=1.0)  # amount differs
    p = c.confirm_payment(k["id"], "bank@tpa.example", "UTR123456789", "2026-12-18")
    assert p["state"] == "paid" and abs(p["payment"]["net"] + p["payment"]["tds"] - k["settled_amount"]) < 0.01
    assert "UTR123456789" in p["advice"] and "TDS at 10%" in p["advice"]
    assert c.confirm_payment(k["id"], "bank@tpa.example", "UTR123456789", "2026-12-18")["state"] == "paid"   # duplicate ack
    r = c.reconcile([{"date": "2026-12-19", "amount": str(p["payment"]["net"]), "ref": "XYZ999999999"},
                     {"date": "2026-12-19", "amount": "77.00", "ref": "NOPE00000000"}], "finance@tpa.example")
    assert r["matched"] and r["matched"][0]["how"] == "amount and date"
    assert len(r["statement_rows_unmatched"]) == 1 and r["payments_not_in_statement"] == []
    assert c.get(k["id"])["payment"]["reconciled"]


def test_failed_payment_then_new_instruction_and_statement_confirms(c):
    k = _settled(c)
    c.instruct_payment(k["id"], "finance@tpa.example", 0)
    f = c.fail_payment(k["id"], "finance@tpa.example", "returned by the bank: account closed")
    assert f["state"] == "payment_failed" and f["payment_history"][0]["status"] == "failed"
    i = c.instruct_payment(k["id"], "finance@tpa.example", 0)
    assert i["payment"]["instruction_id"].endswith("-p2")
    import datetime as dt
    day = dt.date.fromtimestamp(c.now()).isoformat()
    r = c.reconcile([{"date": day, "amount": str(i["payment"]["net"]), "ref": "UTR888888888"}], "finance@tpa.example")
    done = c.get(k["id"])
    assert r["matched"] and done["state"] == "paid" and done["payment"]["utr"] == "UTR888888888"


def test_denial_letter_appeal_and_grievance(c):
    k = _new(c)
    k = c.deny(k["id"], DESK, "Treatment is cosmetic", "Demo schedule 7.2: cosmetic procedures")
    letter = c.denial_letter(k["id"])
    assert "Demo schedule 7.2" in letter["text"] and "Insurance Ombudsman" in letter["text"] and letter["appeal_by"]
    a = c.appeal(k["id"], DOCTOR, "The procedure is reconstructive after an injury; records attached")
    assert a["state"] == "appeal" and not a["appeal"]["late"]
    with pytest.raises(ClaimError):
        c.decide_appeal(k["id"], DESK, "overturned", "agree")           # the denier cannot decide the appeal
    with pytest.raises(ClaimError):
        c.decide_appeal(k["id"], "lead@tpa.example", "maybe", "x")
    d = c.decide_appeal(k["id"], "lead@tpa.example", "overturned", "Injury records support reconstruction")
    assert d["state"] == "requested" and d["appeal"]["outcome"] == "overturned"
    k2 = c.deny(_new(c)["id"], DESK, "Not covered", "Demo schedule 7.3")
    c.appeal(k2["id"], DOCTOR, "please review")
    u = c.decide_appeal(k2["id"], "lead@tpa.example", "upheld", "Exclusion clearly applies")
    assert u["state"] == "denied_final"
    g = c.grievance(k2["id"], "patient:demo", "I disagree with the exclusion")
    assert g["grievances"][0]["channel"] == "insurer grievance cell"


def test_coverage_check_at_preauth(c):
    ok = c.request(DOCTOR, "Demo Patient 2", "Demo Hospital (fictional)", PED, "demo-policy-ped", "dengue fever", 30000, 3,
                   admission_date="2026-12-01")
    assert not ok["eligibility"]["blocking"] and ok["eligibility"]["coverage"]["advice"] == "Policy in force and member matched."
    stranger = c.request(DOCTOR, "Someone Else", "Demo Hospital (fictional)", PED, "demo-policy-ped", "dengue fever", 30000, 3,
                         admission_date="2026-12-01")
    assert stranger["eligibility"]["blocking"] and any("not listed as a member" in r for r in stranger["eligibility"]["reasons"])
    late = c.request(DOCTOR, "Demo Patient 2", "Demo Hospital (fictional)", PED, "demo-policy-ped", "dengue fever", 30000, 3,
                     admission_date="2027-11-01")
    assert any("outside the cover period" in r for r in late["eligibility"]["reasons"])
    with pytest.raises(ClaimError):
        c.approve(late["id"], DESK, 20000)
    lapsed = c.request(DOCTOR, "Demo Patient 2", "Demo Hospital (fictional)", {**PED, "status": "lapsed"}, "demo-policy-ped",
                       "dengue fever", 30000, 3, admission_date="2026-12-01")
    assert lapsed["eligibility"]["blocking"]
    unknown = _new(c)                                                  # demo policy 1 has no dates or members: not checked
    assert not unknown["eligibility"]["blocking"]
    assert {f["status"] for f in unknown["eligibility"]["coverage"]["findings"]} >= {"not_checked"}


def test_reconcile_by_utr_and_amount_mismatch(c):
    k = _settled(c)
    p = c.pay(k["id"], "finance@tpa.example", "UTR555555555", "2026-12-18", 0)
    bad = c.reconcile([{"date": "2026-12-25", "amount": "1.00", "ref": "UTR555555555"}], "f@x")
    assert bad["matched"] == [] and "amount differs" in bad["statement_rows_unmatched"][0]["why"]
    assert bad["payments_not_in_statement"][0]["claim"] == k["id"]
    ok = c.reconcile([{"date": "2026-12-25", "amount": str(p["payment"]["net"]), "ref": "UTR555555555"}], "f@x")
    assert ok["matched"][0]["how"] == "UTR"


def test_api_reconcile_csv_and_settings(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from codingict import api
    monkeypatch.setattr(api, "ws", lambda *a, **k: SimpleNamespace(root=tmp_path))
    monkeypatch.setenv("CODINGICT_TDS_PCT", "2")
    cl = TestClient(api.app)
    s = cl.get("/tpa/settings").json()
    assert s["tds_pct"] == 2.0 and s["limits"]["coder"] == 100000.0
    csv_text = "Txn Date,Narration,Debit Amount\n19/12/2026,NEFT/UTR777777777/DEMO HOSPITAL,1000.00\n"
    r = cl.post("/tpa/reconcile", json={"csv": csv_text}).json()
    assert r["statement_rows_unmatched"][0]["ref"] == "UTR777777777" and r["statement_rows_unmatched"][0]["date"] == "2026-12-19"
    assert cl.post("/tpa/reconcile", json={"csv": "a,b\n1,2"}).status_code == 422


def test_email_alerts_sent_once_to_assignee_or_desk(c, tmp_path):
    from codingict.tpa.alerts import Sent, collect, run
    k = _new(c)
    c.assign(k["id"], DESK, "mo@tpa.example")
    k2 = _new(c)
    base = c.now()
    c.now = lambda: base + 50 * 60                                        # 50 of 60 minutes used
    a = collect(c)
    assert {x["claim"] for x in a} == {k["id"], k2["id"]} and all("Due soon" in x["subject"] for x in a)
    sent = Sent(tmp_path / "alerts.sqlite")
    assert run(c, sent, settings=None)["configured"] is False
    box = []
    cfg = {"from": "alerts@tpa.example", "desk": ["desk@tpa.example"]}
    r = run(c, sent, mailer=lambda m, s: box.append(m), settings=cfg)
    assert r["sent"] == 2 and {m["To"] for m in box} == {"mo@tpa.example", "desk@tpa.example"}
    assert run(c, sent, mailer=lambda m, s: box.append(m), settings=cfg)["sent"] == 0     # never repeated
    c.now = lambda: base + 70 * 60                                        # now overdue: a new, urgent alert
    r = run(c, sent, mailer=lambda m, s: box.append(m), settings=cfg)
    assert r["sent"] == 2 and box[-1]["X-Priority"] == "1" and "Missed" in box[-1]["Subject"]


def test_enhancement_history_keeps_each_approval(c):
    k = c.approve(_new(c)["id"], DESK, 30000, "initial")
    k = c.enhance(k["id"], DOCTOR, 45000, "two more days in the ward", ["daily progress notes.pdf"])
    with pytest.raises(ClaimError):
        c.approve(k["id"], DESK, 20000)                                    # an enhancement cannot lower the approval
    k = c.approve(k["id"], DESK, 40000, "one day justified")
    a = k["approvals"]
    assert [x["kind"] for x in a] == ["initial", "enhancement"]
    assert a[1]["previous"] == 30000 and a[1]["delta"] == 10000 and a[1]["requested"] == 45000
    assert a[1]["reason"] == "two more days in the ward" and a[1]["documents"] == ["daily progress notes.pdf"]


def test_letters_by_email(c):
    from codingict.tpa.letters import send
    k = _settled(c)
    box, cfg = [], {"from": "claims@tpa.example", "desk": []}
    with pytest.raises(ClaimError):
        send(c, k["id"], "settlement", DESK, mailer=lambda m, s: box.append(m), settings=cfg)        # no address yet
    c.set_contacts(k["id"], DESK, "billing@hospital.example", "patient@example.test")
    with pytest.raises(ClaimError):
        c.set_contacts(k["id"], DESK, "not-an-email", None)
    r = send(c, k["id"], "settlement", DESK, mailer=lambda m, s: box.append(m), settings=cfg)
    assert r["sent_to"] == "billing@hospital.example" and "Settled amount" in box[0].get_content()
    assert "Deductions:" in box[0].get_content()
    with pytest.raises(ClaimError):
        send(c, k["id"], "payment_advice", DESK, mailer=lambda m, s: box.append(m), settings=cfg)    # not paid yet
    with pytest.raises(ClaimError):
        send(c, k["id"], "settlement", DESK, settings=None) if False else send(c, k["id"], "denial", DESK, "patient",
                                                                               mailer=lambda m, s: None, settings=cfg)
    kinds = [e["kind"] for e in c.get(k["id"])["events"]]
    assert "LetterQueued" in kinds and "MessageSent" in kinds, " ".join(kinds)


def test_desk_metrics(c):
    from codingict.tpa.metrics import compute
    k = _settled(c)
    d = c.deny(_new(c)["id"], DESK, "Not covered", "Demo 7.3")
    c.appeal(d["id"], DOCTOR, "review please")
    c.decide_appeal(d["id"], "lead@tpa.example", "overturned", "covered after all")
    q = _new(c)
    c.query(q["id"], DESK, "send the admission notes")
    m = compute(c)
    assert m["claims"] == 3 and m["denial_rate_pct"] == round(100 / 3, 1) and m["appeal_overturn_pct"] == 100.0
    assert m["query_rate_pct"] == round(100 / 3, 1) and m["preauth_decision_minutes"]["n"] == 2
    assert m["bill_to_settlement_hours"]["n"] == 1 and m["by_state"]["settled"] == 1


def test_investigation_blocks_settlement_until_closed_by_someone_else(c):
    k = c.approve(_new(c)["id"], DESK, 30000)
    k = c.discharge(k["id"], DOCTOR, BILL)
    for d in k["documents"]["missing"]:
        k = c.add_document(k["id"], DOCTOR, d, f"{d}.pdf")
    k = c.refer(k["id"], DESK, ["Pharmacy is 45% of the bill", "ECG billed twice"])
    with pytest.raises(ClaimError):
        c.refer(k["id"], DESK, ["again"])
    with pytest.raises(ClaimError):
        c.settle(k["id"], "lead@tpa.example", k["proposed_settlement"])
    k = c.investigate(k["id"], "siu@tpa.example", "Pharmacy bills match the prescriptions", "siu@tpa.example")
    assert k["investigation"]["status"] == "in_progress" and k["investigation"]["assigned_to"] == "siu@tpa.example"
    with pytest.raises(ClaimError):
        c.close_investigation(k["id"], DESK, "cleared", "fine")         # the referrer cannot close it
    k = c.close_investigation(k["id"], "siu@tpa.example", "cleared", "Bills and prescriptions agree; duplicate ECG removed")
    assert k["investigation"]["outcome"] == "cleared"
    assert c.settle(k["id"], "lead@tpa.example", k["proposed_settlement"])["state"] == "settled"
    assert c.investigations()[0]["status"] == "closed"


def test_outbox_commits_with_state_retries_and_unknown_needs_a_person(c):
    from codingict.tpa.letters import send
    k = _settled(c)
    c.set_contacts(k["id"], DESK, "billing@hospital.example", None)
    r = send(c, k["id"], "settlement", DESK, settings=None)                    # email not set up: queued, not lost
    assert r["status"] == "queued" and "queued" in r["note"]
    again = send(c, k["id"], "settlement", DESK, settings=None)                # same letter again: one message only
    assert len([m for m in c.outbox() if m["kind"] == "email"]) == 1
    calls = {"n": 0}

    def flaky(m, s):
        calls["n"] += 1
        raise ConnectionError("smtp down")
    from codingict.tpa.letters import email_sender
    out = c.dispatch({"email": email_sender({"from": "x@y.z", "desk": []}, flaky)})
    assert out["retry"] == 1 and c.outbox()[0]["status"] == "queued" and c.outbox()[0]["attempts"] == 1
    base = c.now()
    c.now = lambda: base + 10_000

    def timeout(m, s):
        raise TimeoutError("server did not answer")
    out = c.dispatch({"email": email_sender({"from": "x@y.z", "desk": []}, timeout)})
    assert out["unknown"] == 1 and c.outbox()[0]["status"] == "unknown"
    assert c.dispatch({"email": email_sender({"from": "x@y.z", "desk": []}, lambda m, s: None)})["sent"] == 0   # not resent blindly
    m = c.resolve_message(c.outbox()[0]["id"], "ops@tpa.example", "sent", "Hospital confirmed receipt by phone")
    assert m["status"] == "sent"
    i = c.instruct_payment(k["id"], "finance@tpa.example", 0)
    pay = [m for m in c.outbox() if m["kind"] == "payment_instruction"]
    assert len(pay) == 1 and pay[0]["id"] == i["payment"]["instruction_id"]   # instruction and its message together
    assert c.dispatch({})["skipped"] >= 1                                      # no finance connector: stays queued
