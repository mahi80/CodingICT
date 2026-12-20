"""The ladder's automatic parts (ladder_ops.py): rules that start a case with a team lead, a time limit that moves a
coder's case up, and notices when a case reaches a higher level."""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from codingict import api, ladder_ops, ops_alerts, tpa_api
from test_pipeline import _workspace, pipe  # noqa: F401  (fixture reuse)


# --------------------------------------------------------------------------------------------- start rules
def _llm(agree, outcomes=()):
    return {"agree": agree, "verification": {"objections": [{"outcome": o} for o in outcomes]}}


@pytest.mark.parametrize("rules,s,result,expect", [
    ("", {"llm": _llm(False, ["unresolved"])}, {}, []),
    ("unsettled_ai_objection", {"llm": _llm(False, ["unresolved"])}, {}, ["AI second opinion"]),
    ("unsettled_ai_objection", {"llm": _llm(False, ["rejected", "unresolved"])}, {}, ["AI second opinion"]),
    ("unsettled_ai_objection", {"llm": _llm(False, [])}, {}, ["AI second opinion"]),
    ("unsettled_ai_objection", {"llm": _llm(False, ["rejected"])}, {}, []),
    ("unsettled_ai_objection", {"llm": {**_llm(False, []), "agree_after_verification": True}}, {}, []),
    ("unsettled_ai_objection", {"llm": _llm(True)}, {}, []),
    ("hard_finding", {}, {"validation": [{"severity": "hard"}]}, ["hard validation finding"]),
    ("hard_finding", {}, {"validation": [{"severity": "soft"}]}, []),
    ("charge_over:500", {"charge": 650.0}, {}, ["650.00 is above 500.00"]),
    ("charge_over:500", {"charge": 500.0}, {}, []),
    ("charge_over:oops", {"charge": 9e9}, {}, []),
    ("em:99215|99205", {}, {"em": {"code": "99215"}}, ["E/M level 99215"]),
    ("em:99215|99205", {}, {"em": {"code": "99214"}}, []),
    ("hard_finding, charge_over:100", {"charge": 200}, {"validation": [{"severity": "hard"}]}, ["hard", "200.00"]),
])
def test_which_rules_start_a_case_with_a_team_lead(monkeypatch, rules, s, result, expect):
    monkeypatch.setenv("CODINGICT_LADDER_TEAM_LEAD_WHEN", rules)
    out = ladder_ops.start_reasons(s, result)
    assert len(out) == len(expect) and all(e in r for e, r in zip(expect, out)), out
    assert all(r.startswith("Started with a team lead") for r in out)


@pytest.fixture
def ws(pipe, tmp_path):  # noqa: F811
    w = _workspace(pipe[0], tmp_path)
    flow = w.get_flow("autonomous-coding")
    next(n for n in flow["nodes"] if n["type"] == "route.automl")["config"]["threshold"] = 1.01       # nothing auto-codes
    w.save_flow(flow)
    return w, pipe[1]


def test_a_rule_that_applies_starts_the_case_with_a_team_lead_and_says_why(ws, monkeypatch):
    w, encs = ws
    monkeypatch.setattr(ladder_ops, "start_reasons", lambda s, r: ["Started with a team lead: test rule"])
    out = w.submit(encs[2].text, "autonomous-coding", "enc-r", actor="coder@x.example")
    p = out["pending"]
    assert (p["queue"], p["level"], p["home_queue"]) == ("supervisor", 2, "general")
    assert "Started with a team lead: test rule" in p["reasons"]
    # Sent back, it goes to the coder's queue it would have started in.
    back = w.review("enc-r", "return", note="routine, a coder can take it", reviewer="lead@x.example")
    assert back["pending"]["queue"] == "general"


def test_with_no_rules_every_case_starts_with_a_coder(ws, monkeypatch):
    w, encs = ws
    monkeypatch.delenv("CODINGICT_LADDER_TEAM_LEAD_WHEN", raising=False)
    assert w.submit(encs[2].text, "autonomous-coding", "enc-n")["pending"]["queue"] == "general"


# --------------------------------------------------------------------------------------------- time limit
def test_the_time_limit_moves_a_coders_case_up_once_and_then_only_reminds(ws, monkeypatch):
    w, encs = ws
    sent, alerts = [], []
    monkeypatch.setattr(ladder_ops, "send", lambda key, title, detail: sent.append(key))
    monkeypatch.setattr(ops_alerts, "raise_alert", lambda root, key, sev, title, detail, src, **k: alerts.append(key))
    w.submit(encs[2].text, "autonomous-coding", "enc-t")
    monkeypatch.setenv("CODINGICT_LADDER_HOURS", "24")
    assert ladder_ops.timer(w, now=time.time() + 23 * 3600)["moved"] == []                       # not yet
    out = ladder_ops.timer(w, now=time.time() + 25 * 3600)
    assert out["moved"] == ["enc-t"] and sent == ["ladder.enc-t"]
    p = w.view("enc-t")["pending"]
    assert p["queue"] == "supervisor" and p["passed"][-1]["by"] == ladder_ops.SYSTEM and "time limit" in p["passed"][-1]["note"]
    # Just moved (stamped now): the clock starts again at the team lead's level.
    assert ladder_ops.timer(w, now=time.time() + 23 * 3600)["reminded"] == []
    again = ladder_ops.timer(w, now=time.time() + 25 * 3600)
    assert again["moved"] == [] and again["reminded"] == ["enc-t"] and alerts == ["ladder.overdue.enc-t"]
    assert w.view("enc-t")["pending"]["queue"] == "supervisor"                                   # a physician gets no overflow


def test_the_system_passing_it_up_does_not_stop_the_team_lead_deciding(ws, monkeypatch):
    w, encs = ws
    monkeypatch.setattr(ladder_ops, "send", lambda *a: None)
    w.submit(encs[2].text, "autonomous-coding", "enc-d")
    monkeypatch.setenv("CODINGICT_LADDER_HOURS", "1")
    ladder_ops.timer(w, now=time.time() + 2 * 3600)
    from codingict import ladder
    waiting = w.view("enc-d")["pending"]
    assert ladder.refusal("supervisor", True, waiting["queue"], "approve", waiting["passed"], "lead@x.example") is None


def test_the_clock_runs_from_the_last_move_not_from_when_the_case_arrived(ws, monkeypatch):
    w, encs = ws
    alerts = []
    monkeypatch.setattr(ops_alerts, "raise_alert", lambda root, key, sev, title, detail, src, **k: alerts.append(key))
    monkeypatch.setattr(ladder_ops, "send", lambda *a: None)
    w.submit(encs[2].text, "autonomous-coding", "enc-m")
    w.review("enc-m", "escalate", note="needs a lead", reviewer="coder@x.example")              # moved now
    w.conn.execute("UPDATE encounters SET created=? WHERE id=?", (time.time() - 100 * 3600, "enc-m"))   # arrived long ago
    w.conn.commit()
    monkeypatch.setenv("CODINGICT_LADDER_HOURS", "24")
    assert ladder_ops.timer(w, now=time.time() + 23 * 3600)["reminded"] == [] and alerts == []
    assert ladder_ops.timer(w, now=time.time() + 25 * 3600)["reminded"] == ["enc-m"]


def test_off_by_default(ws, monkeypatch):
    w, encs = ws
    monkeypatch.delenv("CODINGICT_LADDER_HOURS", raising=False)
    w.submit(encs[2].text, "autonomous-coding", "enc-o")
    assert ladder_ops.timer(w, now=time.time() + 999 * 3600) == {"enabled": False}
    assert w.view("enc-o")["pending"]["queue"] == "general"


# --------------------------------------------------------------------------------------------- notices and counts
TOKEN = {"x-backend-token": "t"}


@pytest.fixture
def signed_in(ws, tmp_path, monkeypatch):
    w, encs = ws
    monkeypatch.setattr(api, "BACKEND_TOKEN", "t")
    monkeypatch.setattr(api, "ws", lambda *a, **k: w)
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setenv("APPROVED_EMAILS", "coder@x.example,lead@x.example")
    monkeypatch.setenv("USER_ROLES", "coder@x.example:coder,lead@x.example:supervisor")
    api.users.cache_clear()
    c = TestClient(api.app)
    for e in ("coder@x.example", "lead@x.example"):
        c.post("/auth/users/login", headers=TOKEN, json={"email": e, "name": e, "provider": "google", "email_verified": True})
    w.submit(encs[2].text, "autonomous-coding", "enc-a")
    w.submit(encs[3].text, "autonomous-coding", "enc-b")
    yield c, w
    api.users.cache_clear()


def test_passing_a_case_up_sends_a_notice_and_the_counts_follow(signed_in, monkeypatch):
    c, w = signed_in
    sent = []
    monkeypatch.setattr(ladder_ops, "send", lambda key, title, detail: sent.append((key, title)))
    before = {l["level"]: l["waiting"] for l in c.get("/review-ladder", headers={**TOKEN, "x-user-email": "coder@x.example"}).json()["levels"]}
    assert before == {1: 2, 2: 0, 3: 0}
    r = c.post("/encounters/enc-a/review", headers={**TOKEN, "x-user-email": "coder@x.example"},
               json={"action": "escalate", "note": "not sure about the second code"})
    assert r.status_code == 200
    assert sent == [("ladder.enc-a", "Waiting for a team lead: enc-a")]
    after = {l["level"]: l["waiting"] for l in c.get("/review-ladder", headers={**TOKEN, "x-user-email": "lead@x.example"}).json()["levels"]}
    assert after == {1: 1, 2: 1, 3: 0}
    # A decision sends nothing.
    c.post("/encounters/enc-b/review", headers={**TOKEN, "x-user-email": "coder@x.example"}, json={"action": "approve"})
    assert len(sent) == 1


def test_a_notice_never_raises_and_needs_no_channel(monkeypatch):
    monkeypatch.delenv("ALERT_WEBHOOK_URL", raising=False)
    calls = []
    monkeypatch.setattr(ops_alerts, "deliver", lambda alert, *a, **k: calls.append(alert) or (_ for _ in ()).throw(RuntimeError("down")))
    ladder_ops.send("ladder.x", "t", "d")
    for _ in range(50):
        if calls:
            break
        time.sleep(0.02)
    assert calls and calls[0]["severity"] == "info" and calls[0]["source"] == "ladder"
    quiet = []
    monkeypatch.setattr(ladder_ops, "send", lambda *a: quiet.append(a))
    ladder_ops.notify(None, "enc-x", 1, "n", "a")           # level 1 is no news
    assert quiet == []


def test_the_desk_counts_claims_by_level_and_a_pass_up_sends_a_notice(tmp_path, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "ws", lambda *a, **k: SimpleNamespace(root=tmp_path))
    tpa_api._claims.cache_clear()
    sent = []
    monkeypatch.setattr(ladder_ops, "send", lambda key, title, detail: sent.append((key, title)))
    c = TestClient(api.app)
    cid = c.post("/tpa/claims", json={"patient": "Synthetic", "hospital": "Demo Hospital (fictional)", "policy_id": "demo-policy-1",
                                      "diagnosis": "synthetic", "estimate": 50000}).json()["id"]
    assert c.get("/tpa/settings").json()["waiting_by_level"] == {"1": 1, "2": 0, "3": 0}
    assert c.post(f"/tpa/claims/{cid}/pass-up", json={"note": "needs a lead"}).status_code == 200
    assert c.get("/tpa/settings").json()["waiting_by_level"] == {"1": 0, "2": 1, "3": 0}
    assert sent == [(f"desk.{cid}", f"Claim {cid} is waiting for a team lead")]
    tpa_api._claims.cache_clear()


def test_cases_from_before_the_start_time_and_showcase_cases_are_left_alone(ws, monkeypatch):
    w, encs = ws
    monkeypatch.setattr(ladder_ops, "send", lambda *a: None)
    monkeypatch.setattr(ops_alerts, "raise_alert", lambda *a, **k: None)
    w.submit(encs[2].text, "autonomous-coding", "enc-old")
    w.conn.execute("UPDATE encounters SET created=? WHERE id=?", (time.time() - 10 * 3600, "enc-old"))
    w.conn.execute("UPDATE encounters SET flow_id=? WHERE id=?", ("showcase-coding", "enc-old"))
    w.conn.commit()
    w.submit(encs[3].text, "autonomous-coding", "enc-new")
    monkeypatch.setenv("CODINGICT_LADDER_HOURS", "0.5")
    import datetime as dt
    monkeypatch.setenv("CODINGICT_LADDER_FROM", dt.datetime.fromtimestamp(time.time() - 20 * 3600, dt.timezone.utc).isoformat())
    out = ladder_ops.timer(w, now=time.time() + 3600)
    assert out["moved"] == ["enc-new"]                       # enc-old arrived after the start, but is a Showcase case
    w.conn.execute("UPDATE encounters SET flow_id=? WHERE id=?", ("autonomous-coding", "enc-old"))
    w.conn.commit()
    monkeypatch.setenv("CODINGICT_LADDER_FROM", dt.datetime.fromtimestamp(time.time() - 3600, dt.timezone.utc).isoformat())
    assert ladder_ops.timer(w, now=time.time() + 3600)["moved"] == []                 # it arrived before the start time
    monkeypatch.setenv("CODINGICT_LADDER_FROM", "not a time")
    assert ladder_ops.since() == 0.0
    monkeypatch.setenv("CODINGICT_LADDER_FROM", "2026-12-20T09:15:00Z")
    assert ladder_ops.since() == dt.datetime(2026, 12, 20, 9, 15, tzinfo=dt.timezone.utc).timestamp()
