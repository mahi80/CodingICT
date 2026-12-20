"""The India desk's approval ladder: a processor, a team lead, a doctor. Each level approves and settles up to its
own limit, a claim can be passed up one level with a reason and sent back with a note, and whoever passed it up does
not decide it at the level it went to."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from codingict import api, market, tpa_api
from codingict.tpa import ClaimError, Claims

ROOT = Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / "data/policies/demo-policy-1.json").read_text())
BILL = (ROOT / "data/demo/bills/bill_1.txt").read_text()
HOSPITAL, PROC, LEAD, DOC = "hospital@example.test", "proc@tpa.example", "lead@tpa.example", "doc@tpa.example"


@pytest.fixture()
def c(tmp_path):
    return Claims(tmp_path / "tpa.sqlite")


def _new(c, estimate=150000.0):
    return c.request(HOSPITAL, "Demo Patient 1", "Demo Hospital (fictional)", POLICY, "demo-policy-1",
                     "type 2 diabetes with hypertension", estimate, 3)


# --------------------------------------------------------------------------------------------- in the store
def test_a_claim_waits_at_the_first_level_until_someone_passes_it_up(c):
    k = _new(c)
    assert "level" not in k and c.list()[0]["level"] == 1
    with pytest.raises(ClaimError, match="say why you are passing it up"):
        c.pass_up(k["id"], PROC, " ")
    k = c.pass_up(k["id"], PROC, "above my limit, and the diagnosis needs a second look")
    assert k["level"] == 2 and c.list()[0]["level"] == 2
    hop = k["passed"][0]
    assert (hop["action"], hop["from"], hop["to"], hop["by"]) == ("up", 1, 2, PROC) and hop["note"].startswith("above my limit")
    k = c.pass_up(k["id"], LEAD, "is the stay medically needed?")
    assert k["level"] == 3 and len(k["passed"]) == 2
    with pytest.raises(ClaimError, match="no level above the doctor"):
        c.pass_up(k["id"], DOC, "higher still")
    assert [e["kind"] for e in k["events"] if e["kind"] in ("PassedUp", "SentBack")] == ["PassedUp", "PassedUp"]


def test_a_claim_can_be_sent_back_one_level_with_a_note(c):
    k = _new(c)
    with pytest.raises(ClaimError, match="first level"):
        c.send_back(k["id"], LEAD, "nothing to send back")
    c.pass_up(k["id"], PROC, "needs a lead")
    c.pass_up(k["id"], LEAD, "needs a doctor")
    with pytest.raises(ClaimError, match="say why you are sending it back"):
        c.send_back(k["id"], DOC, "")
    k = c.send_back(k["id"], DOC, "stay is justified; approve as asked")
    assert k["level"] == 2 and k["passed"][-1]["action"] == "back" and k["passed"][-1]["by"] == DOC
    k = c.send_back(k["id"], LEAD, "within your limit after all")
    assert k["level"] == 1
    assert [e["kind"] for e in k["events"] if e["kind"] in ("PassedUp", "SentBack")] == ["PassedUp", "PassedUp", "SentBack", "SentBack"]


def test_only_the_level_it_waits_for_or_a_higher_one_decides_it(c):
    k = _new(c)
    c.pass_up(k["id"], PROC, "needs a lead")
    with pytest.raises(ClaimError, match="waiting for a team lead"):
        c.approve(k["id"], PROC, 90000, level=1)
    with pytest.raises(ClaimError, match="waiting for a team lead"):
        c.deny(k["id"], PROC, "not covered", "clause 4.2", level=1)
    with pytest.raises(ClaimError, match="a processor cannot move it"):
        c.pass_up(k["id"], PROC, "to the doctor then", level=1)
    with pytest.raises(ClaimError, match="a processor cannot move it"):
        c.send_back(k["id"], PROC, "back to me", level=1)
    done = c.approve(k["id"], DOC, 90000, level=3)                  # a doctor may decide what waits for a team lead
    assert done["state"] == "approved" and "level" not in done      # decided: the next step starts at the first level
    assert c.list()[0]["level"] == 1 and len(done["passed"]) == 1   # the way it took is kept


def test_whoever_passed_it_up_does_not_decide_it_there(c):
    k = _new(c)
    c.pass_up(k["id"], LEAD, "I would like another lead on this")
    with pytest.raises(ClaimError, match="you passed this claim up yourself"):
        c.approve(k["id"], LEAD, 90000, level=2)
    with pytest.raises(ClaimError, match="you passed this claim up yourself"):
        c.deny(k["id"], LEAD.upper(), "not covered", "clause 4.2", level=2)
    assert c.approve(k["id"], "lead2@tpa.example", 90000, level=2)["state"] == "approved"
    # After it was sent back, nobody's pass-up stands.
    k2 = _new(c)
    c.pass_up(k2["id"], LEAD, "second lead please")
    c.send_back(k2["id"], "lead2@tpa.example", "fine as it is")
    assert c.approve(k2["id"], LEAD, 90000, level=2)["state"] == "approved"


def test_settlement_is_held_to_the_same_ladder(c):
    k = _new(c, 40000)
    k = c.approve(k["id"], PROC, 40000, level=1)
    k = c.discharge(k["id"], HOSPITAL, BILL)
    for d in k["documents"]["missing"]:
        k = c.add_document(k["id"], HOSPITAL, d, f"{d}.pdf")
    c.pass_up(k["id"], PROC, "the bill has two lines I cannot place")
    with pytest.raises(ClaimError, match="waiting for a team lead"):
        c.settle(k["id"], PROC, k["proposed_settlement"], level=1)
    done = c.settle(k["id"], LEAD, k["proposed_settlement"], level=2)
    assert done["state"] == "settled" and "level" not in done


def test_a_closed_claim_does_not_move_and_the_limit_says_who_can(c):
    k = _new(c)
    with pytest.raises(ClaimError, match=r"above your approval limit of 100,000.00: pass the claim up, a team lead must do this step"):
        c.approve(k["id"], PROC, 120000, limit=100000, level=1, needs="team lead")
    with pytest.raises(ClaimError, match="a doctor must do this step"):
        c.approve(k["id"], LEAD, 120000, limit=50000, level=2, needs="doctor")
    c.deny(k["id"], LEAD, "not covered", "clause 4.2", level=2)
    with pytest.raises(ClaimError, match="already denied"):
        c.pass_up(k["id"], PROC, "too late")


def test_the_systems_own_steps_and_callers_that_know_no_levels_work_as_before(c):
    k = _new(c, 30000)
    assert c.approve(k["id"], PROC, 30000)["state"] == "approved"            # no level given: only the limit and the rules


# --------------------------------------------------------------------------------------------- through the API
TOKEN = {"x-backend-token": "t"}
PEOPLE = {PROC: "coder", LEAD: "supervisor", "lead2@tpa.example": "supervisor", DOC: "physician",
          "audit@tpa.example": "auditor", "admin@tpa.example": "platform_admin", HOSPITAL: "coder"}


def _as(email: str) -> dict:
    return {**TOKEN, "x-user-email": email}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "t")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setenv("ADMIN_EMAILS", "admin@tpa.example")
    monkeypatch.setenv("APPROVED_EMAILS", ",".join(PEOPLE))
    monkeypatch.setenv("USER_ROLES", ",".join(f"{e}:{r}" for e, r in PEOPLE.items() if r != "platform_admin"))
    for name in ("CODINGICT_TPA_LIMITS", "ADMINS_CAN_CODE", "MULTI_TENANT"):
        monkeypatch.delenv(name, raising=False)
    market.set_market(tmp_path, "IN", "admin@tpa.example")
    monkeypatch.setattr(api, "ws", lambda *a, **k: SimpleNamespace(root=tmp_path, view=lambda e: None))
    api.users.cache_clear(); tpa_api._claims.cache_clear()
    cl = TestClient(api.app)
    for email in PEOPLE:
        assert cl.post("/auth/users/login", headers=TOKEN, json={"email": email, "name": email, "provider": "google",
                                                                 "email_verified": True}).status_code == 200
    yield cl
    api.users.cache_clear(); tpa_api._claims.cache_clear()


def _request(cl, estimate=150000) -> str:
    r = cl.post("/tpa/claims", headers=_as(HOSPITAL), json={"patient": "Synthetic Patient", "hospital": "Demo Hospital (fictional)",
                                                            "policy_id": "demo-policy-1", "diagnosis": "synthetic", "estimate": estimate})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def test_the_desk_says_what_each_level_may_approve_and_where_you_stand(desk):
    s = desk.get("/tpa/settings", headers=_as(PROC)).json()
    assert s["ladder"] == [{"level": 1, "name": "processor", "role": "coder", "limit": 100000.0},
                           {"level": 2, "name": "team lead", "role": "supervisor", "limit": 500000.0},
                           {"level": 3, "name": "doctor", "role": "physician", "limit": None}]
    assert (s["your_role"], s["your_level"], s["your_limit"]) == ("coder", 1, 100000.0)
    for who, level, limit in ((LEAD, 2, 500000.0), (DOC, 3, None), ("admin@tpa.example", 2, 500000.0), ("audit@tpa.example", 0, 0.0)):
        s = desk.get("/tpa/settings", headers=_as(who)).json()
        assert (s["your_level"], s["your_limit"]) == (level, limit), who


def test_an_amount_above_a_persons_limit_names_who_can_approve_it(desk, monkeypatch):
    cid = _request(desk)
    r = desk.post(f"/tpa/claims/{cid}/approve", headers=_as(PROC), json={"amount": 120000})
    assert r.status_code == 409 and "pass the claim up, a team lead must do this step" in r.json()["detail"]
    assert desk.post(f"/tpa/claims/{cid}/approve", headers=_as(LEAD), json={"amount": 120000}).json()["state"] == "approved"
    # With lower limits set by the organisation, the same amount is a doctor's.
    monkeypatch.setenv("CODINGICT_TPA_LIMITS", json.dumps({"coder": 10000, "supervisor": 50000}))
    cid = _request(desk)
    r = desk.post(f"/tpa/claims/{cid}/approve", headers=_as(LEAD), json={"amount": 120000})
    assert r.status_code == 409 and "a doctor must do this step" in r.json()["detail"]
    r = desk.post(f"/tpa/claims/{cid}/approve", headers=_as("admin@tpa.example"), json={"amount": 120000})
    assert r.status_code == 409 and "a doctor must do this step" in r.json()["detail"]      # an admin is not a doctor
    assert desk.post(f"/tpa/claims/{cid}/approve", headers=_as(DOC), json={"amount": 120000}).json()["state"] == "approved"


def test_passing_up_and_sending_back_through_the_api(desk):
    cid = _request(desk, 60000)
    assert desk.post(f"/tpa/claims/{cid}/pass-up", headers=_as("audit@tpa.example"), json={"note": "please look"}).status_code == 403
    assert desk.post(f"/tpa/claims/{cid}/pass-up", headers=_as(PROC), json={"note": "x"}).status_code == 422       # too short to be a reason
    up = desk.post(f"/tpa/claims/{cid}/pass-up", headers=_as(PROC), json={"note": "the diagnosis and the estimate do not fit"})
    assert up.status_code == 200 and up.json()["level"] == 2
    assert desk.get("/tpa/claims", headers=_as(LEAD)).json()[0]["level"] == 2
    r = desk.post(f"/tpa/claims/{cid}/approve", headers=_as(PROC), json={"amount": 60000})
    assert r.status_code == 409 and "waiting for a team lead" in r.json()["detail"]
    assert desk.post(f"/tpa/claims/{cid}/pass-up", headers=_as(PROC), json={"note": "to the doctor"}).status_code == 409
    assert desk.post(f"/tpa/claims/{cid}/pass-up", headers=_as(LEAD), json={"note": "is admission needed for this?"}).json()["level"] == 3
    for who in (LEAD, "admin@tpa.example"):
        r = desk.post(f"/tpa/claims/{cid}/approve", headers=_as(who), json={"amount": 60000})
        assert r.status_code == 409 and "waiting for a doctor" in r.json()["detail"], who
    back = desk.post(f"/tpa/claims/{cid}/send-back", headers=_as(DOC), json={"note": "admission is justified"})
    assert back.status_code == 200 and back.json()["level"] == 2
    done = desk.post(f"/tpa/claims/{cid}/approve", headers=_as(LEAD), json={"amount": 60000}).json()
    assert done["state"] == "approved" and "level" not in done
    assert [h["action"] for h in done["passed"]] == ["up", "up", "back"]
    assert [e["kind"] for e in done["events"] if e["kind"] in ("PassedUp", "SentBack")] == ["PassedUp", "PassedUp", "SentBack"]


def test_a_doctor_can_approve_and_deny_on_the_desk_and_an_admin_cannot_decide_what_they_passed_up(desk):
    cid = _request(desk, 60000)
    assert desk.post(f"/tpa/claims/{cid}/pass-up", headers=_as("admin@tpa.example"), json={"note": "want a lead on this"}).json()["level"] == 2
    r = desk.post(f"/tpa/claims/{cid}/approve", headers=_as("admin@tpa.example"), json={"amount": 60000})
    assert r.status_code == 409 and "you passed this claim up yourself" in r.json()["detail"]
    denied = desk.post(f"/tpa/claims/{cid}/deny", headers=_as(DOC), json={"text": "not medically needed", "clause": "4.2"})
    assert denied.status_code == 200 and denied.json()["state"] == "denied"


def test_a_physician_answers_on_the_ladders_and_nothing_else(desk):
    cid = _request(desk, 60000)
    for path, body in ((f"/tpa/claims/{cid}/assign", {"to": "me"}),
                       (f"/tpa/claims/{cid}/pay", {"utr": "UTR1234567890", "paid_on": "2026-12-20"}),
                       (f"/tpa/claims/{cid}/instruct-payment", {}),
                       ("/tpa/reconcile", {"csv": "date,amount,utr\n2026-12-20,1,UTR1234567890"}),
                       (f"/tpa/claims/{cid}/appeal-decision", {"outcome": "upheld", "note": "n"}),
                       ("/rcm/claims/x/write-off/approve", {}),
                       ("/encounters/x/query/answer", {"reply": "r"})):
        r = desk.post(path, headers=_as(DOC), json=body)
        assert r.status_code == 403 and "physician" in r.json()["detail"], path
    assert desk.post(f"/tpa/claims/{cid}/pass-up", headers=_as(DOC), json={"note": "needs a doctor"}).status_code == 200
    assert api._PHYSICIAN_WRITES.match("/encounters/enc-1/review")     # the coding review is theirs (tested in test_review_ladder)
