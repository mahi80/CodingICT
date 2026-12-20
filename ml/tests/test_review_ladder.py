"""The review ladder: a waiting case is at one of three levels, moves one level at a time, and each level is worked
by the people whose role it is (ladder.py). The AI is not on the ladder."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from codingict import api, ladder
from test_pipeline import _workspace, pipe  # noqa: F401  (fixture reuse)


# --------------------------------------------------------------------------------------------- the rules alone
def test_a_level_is_a_queue_and_the_queue_of_level_two_is_the_one_escalation_always_used():
    assert [ladder.level_of_queue(q) for q in ("general", "behavioral-health", None, "supervisor", "physician")] == [1, 1, 1, 2, 3]
    assert ladder.queue_above("general") == "supervisor" and ladder.queue_above("supervisor") == "physician"
    assert ladder.queue_above("physician") is None
    assert ladder.queue_below("physician", "cardiology") == "supervisor"
    assert ladder.queue_below("supervisor", "cardiology") == "cardiology" and ladder.queue_below("supervisor", None) == "general"
    assert ladder.queue_below("general", "general") is None


def test_a_case_moves_one_level_at_a_time():
    assert ladder.destination("general", "general", "escalate") == "supervisor"
    assert ladder.destination("supervisor", "general", "escalate") == "physician"
    assert ladder.destination("general", "general", "escalate", "supervisor") == "supervisor"
    with pytest.raises(ValueError, match="one level at a time"):
        ladder.destination("general", "general", "escalate", "physician")
    with pytest.raises(ValueError, match="no level above the physician"):
        ladder.destination("physician", "general", "escalate")
    with pytest.raises(ValueError, match="send it back"):
        ladder.destination("supervisor", "general", "escalate", "general")
    with pytest.raises(ValueError, match="send it back"):
        ladder.destination("physician", "general", "escalate", "supervisor")
    # Back down: to the team lead, then to the queue the case came from.
    assert ladder.destination("physician", "cardiology", "return") == "supervisor"
    assert ladder.destination("supervisor", "cardiology", "return") == "cardiology"
    assert ladder.destination("supervisor", None, "return") == "general"
    assert ladder.destination("supervisor", "physician", "return") == "general"          # a home that is no home
    with pytest.raises(ValueError, match="first level"):
        ladder.destination("general", "general", "return")
    with pytest.raises(ValueError):
        ladder.destination("general", "general", "approve")


def test_sideways_to_another_teams_queue_stays_possible_at_the_first_level_only():
    assert ladder.destination("general", "general", "escalate", "behavioral-health") == "behavioral-health"
    with pytest.raises(ValueError, match="already in the queue"):
        ladder.destination("general", "general", "escalate", "general")
    with pytest.raises(ValueError):
        ladder.destination("supervisor", "general", "escalate", "behavioral-health")


def test_a_move_up_or_down_must_say_why_and_a_move_sideways_need_not():
    assert "team lead" in ladder.needs_note("general", "escalate", "supervisor")
    assert "physician" in ladder.needs_note("supervisor", "escalate", "physician")
    assert "answer" in ladder.needs_note("physician", "return", "supervisor")
    assert "sending it back" in ladder.needs_note("supervisor", "return", "general")
    assert ladder.needs_note("general", "escalate", "behavioral-health") is None


@pytest.mark.parametrize("role, admins_code, levels", [
    ("coder", True, {1}), ("supervisor", True, {1, 2}), ("physician", True, {3}), ("auditor", True, set()),
    ("tenant_admin", True, set()), ("platform_admin", True, {1, 2}), ("platform_admin", False, set()), (None, True, set()),
])
def test_which_levels_a_role_works(role, admins_code, levels):
    assert ladder.levels_of_role(role, admins_code) == levels


@pytest.mark.parametrize("role, queue, action, allowed", [
    ("coder", "general", "approve", True), ("coder", "general", "edit", True), ("coder", "general", "escalate", True),
    ("coder", "supervisor", "approve", False), ("coder", "supervisor", "return", False), ("coder", "physician", "return", False),
    ("supervisor", "general", "approve", True), ("supervisor", "supervisor", "edit", True),
    ("supervisor", "supervisor", "escalate", True), ("supervisor", "supervisor", "return", True),
    ("supervisor", "physician", "approve", False), ("supervisor", "physician", "return", False),
    ("physician", "physician", "return", True), ("physician", "physician", "approve", False),
    ("physician", "physician", "edit", False), ("physician", "physician", "reject", False),
    ("physician", "physician", "escalate", False), ("physician", "supervisor", "approve", False),
    ("physician", "general", "approve", False),
    ("platform_admin", "general", "approve", True), ("platform_admin", "supervisor", "approve", True),
    ("platform_admin", "physician", "return", False),          # nobody answers as a physician without the role
    ("auditor", "general", "approve", False), ("tenant_admin", "general", "approve", False),
])
def test_who_may_do_what_at_which_level(role, queue, action, allowed):
    why = ladder.refusal(role, True, queue, action)
    assert (why is None) == allowed, why
    if not allowed:
        assert len(why) > 20                     # a sentence for the person, not a code


def test_whoever_passed_a_case_up_does_not_decide_it_there():
    up = [{"action": "escalate", "from": "general", "to": "supervisor", "by": "Lead@X.example", "note": "unsure"}]
    assert "another person" in ladder.refusal("supervisor", True, "supervisor", "approve", up, "lead@x.example")
    assert "another person" in ladder.refusal("platform_admin", True, "supervisor", "edit", up, "LEAD@x.example")
    assert ladder.refusal("supervisor", True, "supervisor", "approve", up, "other@x.example") is None
    # They may still send it back or pass it further: neither decides it.
    assert ladder.refusal("supervisor", True, "supervisor", "return", up, "lead@x.example") is None
    assert ladder.refusal("supervisor", True, "supervisor", "escalate", up, "lead@x.example") is None
    # Once it has been sent back down, nobody's pass-up stands; and a move sideways is not a pass-up.
    back = up + [{"action": "return", "from": "supervisor", "to": "general", "by": "other@x.example"}]
    assert ladder.refusal("supervisor", True, "general", "approve", back, "lead@x.example") is None
    side = [{"action": "escalate", "from": "general", "to": "cardiology", "by": "lead@x.example"}]
    assert ladder.refusal("supervisor", True, "cardiology", "approve", side, "lead@x.example") is None
    answered = up + [{"action": "escalate", "from": "supervisor", "to": "physician", "by": "second@x.example"},
                     {"action": "return", "from": "physician", "to": "supervisor", "by": "doc@x.example"}]
    assert ladder.refusal("supervisor", True, "supervisor", "approve", answered, "second@x.example") is None


def test_of_several_named_queues_the_highest_level_wins():
    assert ladder.highest([None, "cardiology", "supervisor", "general"]) == "supervisor"
    assert ladder.highest(["physician", "supervisor"]) == "physician"
    assert ladder.highest(["cardiology", "general"]) == "cardiology" and ladder.highest([None, None]) is None


# --------------------------------------------------------------------------------------------- in the store
@pytest.fixture
def waiting(pipe, tmp_path):  # noqa: F811
    """A workspace with one case waiting for a coder in the general queue."""
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    flow = ws.get_flow("autonomous-coding")
    next(n for n in flow["nodes"] if n["type"] == "route.automl")["config"]["threshold"] = 1.01       # nothing is auto-coded
    ws.save_flow(flow)
    out = ws.submit(encs[2].text, "autonomous-coding", "enc-a", actor="coder@x.example")
    assert out["status"] == "pending_review"
    return ws


def test_two_conventions_naming_queues_start_the_case_at_the_higher_level(pipe, tmp_path, monkeypatch):  # noqa: F811
    """A convention that names a coder's queue does not undo one that asks for a team lead, whichever comes first."""
    from codingict import flow as flow_mod
    held = [{"source": "customer_convention", "record": "r1", "queue": "liability", "reason": "Liability team codes these"},
            {"source": "customer_convention", "record": "r2", "queue": "supervisor", "reason": "A team lead signs these off"}]
    monkeypatch.setattr(flow_mod, "_holds", lambda s, ctx: held)
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    out = ws.submit(encs[2].text, "autonomous-coding", "enc-conv", actor="coder@x.example")
    w = out["pending"]
    assert (w["queue"], w["level"], w["home_queue"]) == ("supervisor", 2, "general")


def test_a_case_starts_at_the_first_level(waiting):
    p = waiting.view("enc-a")["pending"]
    assert (p["queue"], p["level"], p["home_queue"], p["passed"]) == ("general", 1, "general", [])


def test_up_to_the_team_lead_up_to_the_physician_and_back_down(waiting):
    ws = waiting
    with pytest.raises(ValueError, match="Add a note: say why this needs a team lead"):
        ws.review("enc-a", "escalate", reviewer="coder@x.example")
    with pytest.raises(ValueError, match="Add a note"):
        ws.review("enc-a", "escalate", note=" ?", reviewer="coder@x.example")
    up = ws.review("enc-a", "escalate", note="unsure about the visit level", reviewer="coder@x.example")
    p = up["pending"]
    assert up["status"] == "pending_review" and (p["queue"], p["level"], p["home_queue"]) == ("supervisor", 2, "general")
    hop = p["passed"][0]
    assert (hop["action"], hop["from"], hop["to"], hop["by"], hop["note"]) == (
        "escalate", "general", "supervisor", "coder@x.example", "unsure about the visit level") and hop["at"] > 0
    assert [e["queue"] for e in ws.encounters("pending_review")] == ["supervisor"]          # the list can be filtered by level

    with pytest.raises(ValueError, match="one level at a time|send it back"):
        ws.review("enc-a", "escalate", to_queue="general", note="back please", reviewer="lead@x.example")
    doc = ws.review("enc-a", "escalate", note="is the heart failure acute on chronic?", reviewer="lead@x.example")["pending"]
    assert (doc["queue"], doc["level"]) == ("physician", 3) and len(doc["passed"]) == 2
    with pytest.raises(ValueError, match="no level above the physician"):
        ws.review("enc-a", "escalate", note="higher still", reviewer="doc@x.example")

    with pytest.raises(ValueError, match="Add a note: write your answer"):
        ws.review("enc-a", "return", reviewer="doc@x.example")
    back = ws.review("enc-a", "return", note="chronic; no acute episode documented", reviewer="doc@x.example")["pending"]
    assert (back["queue"], back["level"]) == ("supervisor", 2)
    assert back["passed"][-1]["note"] == "chronic; no acute episode documented" and back["passed"][-1]["by"] == "doc@x.example"
    down = ws.review("enc-a", "return", note="please code it as chronic", reviewer="lead@x.example")["pending"]
    assert (down["queue"], down["level"], len(down["passed"])) == ("general", 1, 4)
    with pytest.raises(ValueError, match="first level"):
        ws.review("enc-a", "return", note="further down", reviewer="coder@x.example")

    done = ws.review("enc-a", "approve", reviewer="coder@x.example")
    assert done["status"] == "finalized"
    # The decision keeps the whole way the case took, and the audit trail names each move.
    assert [h["to"] for h in done["review"]["passed"]] == ["supervisor", "physician", "supervisor", "general"]
    events = [(e["event_type"], e["payload"].get("from_level"), e["payload"].get("to_level")) for e in ws.audit("enc-a")
              if e["event_type"].startswith("HumanReview") and e["event_type"] != "HumanReviewRequested"]
    assert events == [("HumanReviewEscalated", 1, 2), ("HumanReviewEscalated", 2, 3), ("HumanReviewReturned", 3, 2),
                      ("HumanReviewReturned", 2, 1), ("HumanReviewCompleted", None, None)]


def test_a_team_lead_can_decide_at_the_second_level(waiting):
    ws = waiting
    ws.review("enc-a", "escalate", note="second opinion please", reviewer="coder@x.example")
    done = ws.review("enc-a", "edit", codes=["I10"], em="99213", reason="guideline", reviewer="lead@x.example")
    assert done["status"] == "finalized" and done["review"]["queue"] == "supervisor"


def test_sideways_changes_the_queue_the_case_comes_back_to(waiting):
    ws = waiting
    moved = ws.review("enc-a", "escalate", to_queue="behavioral-health", reviewer="coder@x.example")["pending"]   # no note needed
    assert (moved["queue"], moved["level"], moved["home_queue"]) == ("behavioral-health", 1, "behavioral-health")
    ws.review("enc-a", "escalate", note="needs a lead", reviewer="coder@x.example")
    back = ws.review("enc-a", "return", note="fine as it is", reviewer="lead@x.example")["pending"]
    assert back["queue"] == "behavioral-health"
    with pytest.raises(ValueError, match="one level at a time"):
        ws.review("enc-a", "escalate", to_queue="physician", note="straight to the doctor", reviewer="coder@x.example")


def test_the_question_is_asked_of_the_case_as_it_waits_and_a_refusal_changes_nothing(waiting):
    ws, asked = waiting, []

    def may(case):
        asked.append((case["queue"], case["level"], len(case["passed"])))
        return "not you" if case["level"] == 2 else None
    ws.review("enc-a", "escalate", note="needs a lead", reviewer="coder@x.example", may=may)
    with pytest.raises(ladder.Refused, match="not you"):
        ws.review("enc-a", "approve", reviewer="coder@x.example", may=may)
    assert asked == [("general", 1, 0), ("supervisor", 2, 1)]
    v = ws.view("enc-a")
    assert v["status"] == "pending_review" and v["pending"]["queue"] == "supervisor"
    assert [e["event_type"] for e in ws.audit("enc-a")].count("HumanReviewCompleted") == 0


def test_a_case_that_was_waiting_before_levels_existed_is_read_as_it_stands(waiting):
    """Its stored question has no level, home queue or trail. It is at the level of its queue, and it moves."""
    old = {"queue": "supervisor", "reasons": [], "proposed_codes": ["I10"], "proposed_em": None}
    assert ladder.level_of_queue(old["queue"]) == 2 and ladder.passed_up_by(old["queue"], old.get("passed")) is None
    assert ladder.destination(old["queue"], old.get("home_queue"), "return") == "general"
    assert ladder.refusal("supervisor", True, old["queue"], "approve", old.get("passed"), "lead@x.example") is None


# --------------------------------------------------------------------------------------------- through the API
TOKEN = {"x-backend-token": "t"}
PEOPLE = {"coder@x.example": "coder", "lead@x.example": "supervisor", "lead2@x.example": "supervisor",
          "doc@x.example": "physician", "audit@x.example": "auditor", "admin@x.example": "platform_admin"}


def _as(email: str) -> dict:
    return {**TOKEN, "x-user-email": email}


@pytest.fixture
def signed_in(waiting, tmp_path, monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "t")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setenv("ADMIN_EMAILS", "admin@x.example")
    monkeypatch.setenv("APPROVED_EMAILS", ",".join(PEOPLE))
    monkeypatch.setenv("USER_ROLES", ",".join(f"{e}:{r}" for e, r in PEOPLE.items() if r != "platform_admin"))
    monkeypatch.delenv("ADMINS_CAN_CODE", raising=False)
    monkeypatch.setattr(api, "ws", lambda *a, **k: waiting)
    api.users.cache_clear()
    c = TestClient(api.app)
    for email in PEOPLE:
        assert c.post("/auth/users/login", headers=TOKEN, json={
            "email": email, "name": email, "provider": "google", "email_verified": True}).json()["role"] == PEOPLE[email]
    yield c
    api.users.cache_clear()


def _review(c, who: str, **body):
    return c.post("/encounters/enc-a/review", headers=_as(who), json=body)


def test_each_level_is_worked_by_its_own_people(signed_in):
    c = signed_in
    assert c.get("/review-ladder", headers=_as("coder@x.example")).json() == {
        "time_limit_hours": None, "team_lead_when": [],
        "levels": [{"level": 1, "name": "coder", "queue": None, "waiting": 1}, {"level": 2, "name": "team lead", "queue": "supervisor", "waiting": 0},
                   {"level": 3, "name": "physician", "queue": "physician", "waiting": 0}],
        "you": {"role": "coder", "levels": [1], "signed_in": True}}
    assert c.get("/review-ladder", headers=_as("doc@x.example")).json()["you"] == {"role": "physician", "levels": [3], "signed_in": True}
    assert c.get("/review-ladder", headers=_as("admin@x.example")).json()["you"]["levels"] == [1, 2]

    # Level 1. An auditor has no say (the permission check), a physician has none here (the ladder).
    assert _review(c, "audit@x.example", action="approve").status_code == 403
    r = _review(c, "doc@x.example", action="approve")
    assert r.status_code == 403 and "has not been passed to a physician" in r.json()["detail"]
    r = _review(c, "coder@x.example", action="escalate")
    assert r.status_code == 409 and "Add a note" in r.json()["detail"]
    assert _review(c, "coder@x.example", action="escalate", note="unsure about the level").json()["pending"]["level"] == 2

    # Level 2. Not the coder's any more; a team lead's.
    r = _review(c, "coder@x.example", action="approve")
    assert r.status_code == 403 and "with a team lead (level 2)" in r.json()["detail"]
    assert _review(c, "doc@x.example", action="return", note="my answer").status_code == 403
    assert _review(c, "lead@x.example", action="escalate", note="acute or chronic?").json()["pending"]["level"] == 3

    # Level 3. Only a physician, and only an answer.
    for who in ("coder@x.example", "lead@x.example", "admin@x.example"):
        r = _review(c, who, action="return", note="answering for the doctor")
        assert r.status_code == 403 and "with a physician" in r.json()["detail"], who
    for action, extra in (("approve", {}), ("edit", {"codes": ["I10"], "reason": "guideline"}), ("reject", {"note": "ask"})):
        r = _review(c, "doc@x.example", action=action, **extra)
        assert r.status_code == 403 and "the codes stay with the coding team" in r.json()["detail"], action
    assert _review(c, "doc@x.example", action="return").status_code == 422                       # an answer needs words
    back = _review(c, "doc@x.example", action="return", note="chronic; nothing acute documented").json()
    assert back["pending"]["level"] == 2 and back["pending"]["passed"][-1]["by"] == "doc@x.example"

    # Back at level 2: the lead who asked the physician decides with the answer in hand.
    done = _review(c, "lead@x.example", action="approve")
    assert done.status_code == 200 and done.json()["status"] == "finalized"


def test_the_person_who_passed_it_up_needs_another_person_there(signed_in):
    c = signed_in
    assert _review(c, "lead@x.example", action="escalate", note="want a second lead on this").json()["pending"]["level"] == 2
    r = _review(c, "lead@x.example", action="approve")
    assert r.status_code == 403 and "you passed this case up yourself" in r.json()["detail"]
    assert _review(c, "lead2@x.example", action="approve").json()["status"] == "finalized"


def test_an_admin_who_also_codes_works_the_first_two_levels_and_not_when_duties_are_kept_apart(signed_in, monkeypatch):
    c = signed_in
    assert _review(c, "coder@x.example", action="escalate", note="needs a lead").status_code == 200
    monkeypatch.setenv("ADMINS_CAN_CODE", "0")
    assert _review(c, "admin@x.example", action="approve").status_code == 403                    # no permission to review at all
    monkeypatch.delenv("ADMINS_CAN_CODE")
    assert _review(c, "admin@x.example", action="approve").json()["status"] == "finalized"


def test_with_no_sign_in_nothing_about_roles_is_checked(waiting, monkeypatch):
    """Local development has no sign-in; no role is checked anywhere there, and the ladder still moves by its rules."""
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(api, "ws", lambda *a, **k: waiting)
    c = TestClient(api.app)
    assert c.get("/review-ladder").json()["you"] == {"role": None, "levels": [1, 2, 3], "signed_in": False}
    assert c.post("/encounters/enc-a/review", json={"action": "escalate", "note": "to a lead"}).json()["pending"]["level"] == 2
    assert c.post("/encounters/enc-a/review", json={"action": "return"}).status_code == 422
    assert c.post("/encounters/enc-a/review", json={"action": "return", "note": "back"}).json()["pending"]["level"] == 1


def test_a_physician_can_be_given_the_role_and_holds_no_more_than_it_says(signed_in):
    c = signed_in
    r = c.post("/auth/users/coder@x.example/role", headers=_as("admin@x.example"), json={"role": "physician"})
    assert r.status_code == 200 and r.json()["role"] == "physician"
    assert c.post("/auth/users/coder@x.example/role", headers=_as("admin@x.example"), json={"role": "surgeon"}).status_code == 422
    from codingict.users import permissions_for
    assert permissions_for("physician") == {"read", "review:write"}
    # No flows, no training, no admin pages.
    assert c.get("/auth/users", headers=_as("doc@x.example")).status_code == 403
    assert c.post("/encounters", headers=_as("doc@x.example"), json={"text": "x" * 50, "flow_id": "autonomous-coding"}).status_code == 403
