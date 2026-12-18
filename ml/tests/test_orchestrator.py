"""Milestone 2 exit condition: a complete case runs through the orchestration layer (plan -> tools -> decision)."""
from __future__ import annotations

import json
from pathlib import Path

from codingict.intelligence.orchestrator import PlanStep, check_encounter, decide, plan_for_encounter
from codingict.intelligence.schemas import Decision

ALL = {"read", "encounters:write"}
NOTE = "ASSESSMENT: essential hypertension, stable. Denies chest pain."


def _view(status="pending_review", codes=None, llm=None):
    codes = codes if codes is not None else [{"code": "I10", "evidence": [{"start": 12, "end": 34,
                                                                            "text": "essential hypertension"}]}]
    return {"encounter_id": "enc-1", "status": status, "text": NOTE, "result": {"codes": codes, "llm": llm or {}}}


def test_plan_is_typed_data_and_skips_us_only_tools_outside_the_us():
    plan = plan_for_encounter(_view(llm={"agree": False, "missing_codes": ["E78.5"]}), "2026-12-01")
    assert [p.tool for p in plan] == ["code_validity", "evidence_check", "documentation_gap_detector",
                                      "llm_objection_verifier"]
    assert all(isinstance(p, PlanStep) for p in plan)
    assert [p.tool for p in plan_for_encounter(_view(), "2026-12-01", market="IN")] == ["evidence_check"]


def test_a_supported_finalized_claim_is_ready_and_traced():
    out = check_encounter(_view("finalized"), actor="a@x", permissions=ALL, market="US")
    assert out["decision"] == Decision.READY_FOR_AUTHORIZED_WORKFLOW.value
    assert "No date of service given" in out["reasons"][-1]
    t = out["trace"].to_dict()
    assert [s["tool"] for s in t["steps"]] == ["evidence_check", "documentation_gap_detector"]
    assert t["decision"]["decision"] == out["decision"]


def test_unsupported_and_negated_codes_and_standing_objections():
    neg = _view(codes=[{"code": "R07.9", "evidence": [{"start": 39, "end": 55, "text": "Denies chest pain"}]}])
    assert check_encounter(neg, actor="a", permissions=ALL, market="US")["decision"] in (
        Decision.REJECTED_BY_VALIDATION.value, Decision.INSUFFICIENT_EVIDENCE.value)
    none = _view(codes=[{"code": "E11.9", "evidence": []}])
    assert check_encounter(none, actor="a", permissions=ALL, market="US")["decision"] == \
        Decision.INSUFFICIENT_EVIDENCE.value
    obj = _view(llm={"agree": False, "em_agree": False, "suggested_em": "99215"})
    out = check_encounter(obj, actor="a", permissions=ALL, market="US")
    assert out["decision"] == Decision.NEEDS_HUMAN_APPROVAL.value and "em 99215" in out["reasons"][0]


def test_a_check_that_cannot_run_is_never_a_pass():
    step = PlanStep(tool="code_validity", input={}, why="x")
    d, r = decide(_view("finalized"), [(step, None, {"kind": "timeout"})], "2026-12-01")
    assert d == Decision.NEEDS_HUMAN_APPROVAL and "could not run" in r[0]


def test_open_query_needs_documentation():
    d, _ = decide(_view("query_sent"), [], "2026-12-01")
    assert d == Decision.NEEDS_DOCUMENTATION


def test_missing_permission_stops_the_plan_safely():
    out = check_encounter(_view("finalized"), actor="a", permissions=set(), market="US")
    assert out["decision"] == Decision.NEEDS_HUMAN_APPROVAL.value


def test_end_to_end_on_a_showcase_note_through_the_api(tmp_path, monkeypatch):
    """A real showcase note: coded by the shipped model and the flow, then checked through the orchestration layer."""
    import shutil
    from fastapi.testclient import TestClient
    from codingict import api
    from codingict import llm as llm_mod
    root = Path(__file__).resolve().parents[2]
    monkeypatch.setattr(llm_mod, "review_codes", lambda *a, **k: {
        "agree": False, "missing_codes": [], "unsupported_codes": [], "em_agree": False, "suggested_em": "99215",
        "confidence": 0.9, "rationale": "test", "provider": "test", "model": "test"})
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    shutil.copytree(root / "ml/artifacts/models/synthetic-v1" if (root / "ml/artifacts/models").exists()
                    else root / "artifacts/models/synthetic-v1", tmp_path / "models/synthetic-v1")
    monkeypatch.setattr(api, "DEFAULT_MODEL", "synthetic-v1")
    api.ws.cache_clear()
    try:
        c = TestClient(api.app)
        note = json.loads((root / "data/demo/showcase/cases.json").read_text())["cases"][1]["text"]
        made = c.post("/encounters", json={"text": note, "flow_id": "autonomous-coding"})
        assert made.status_code == 200, made.text
        eid = made.json()["encounter_id"]
        r = c.post(f"/intelligence/check/{eid}?date_of_service=2026-12-01")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["decision"] == Decision.NEEDS_HUMAN_APPROVAL.value      # the E/M objection no rule settles
        tools_run = [s["tool"] for s in body["trace"]["steps"]]
        assert "evidence_check" in tools_run and tools_run[-1] == "llm_objection_verifier"
        assert body["trace"]["decision"]["decision"] == body["decision"]
        assert c.get("/intelligence/traces").json()[0]["task"] == "check_encounter"
        assert c.post("/intelligence/check/nope").status_code == 404
    finally:
        api.ws.cache_clear()


def test_rule_added_codes_use_the_text_the_rule_read():
    """Seen live: Z68.41 added by rule R9 from 'BMI 41.4' was called unsupported because the rule carries no span."""
    note = "VITALS: BP 160/72, BMI 41.4\nASSESSMENT: severe obesity due to excess calories."
    view = {"status": "finalized", "text": note, "result": {"codes": [
        {"code": "Z68.41", "source": "rule", "rule": "R9", "evidence": []},
        {"code": "Z79.84", "source": "rule", "rule": "R8", "evidence": []}]}}
    plan = plan_for_encounter(view, None)
    ev = [p for p in plan if p.tool == "evidence_check"]
    assert [p.input["code"] for p in ev] == ["Z68.41"] and ev[0].input["spans"][0]["text"].startswith("BMI 41")
    out = check_encounter(view, actor="a", permissions=ALL, market="US")
    assert out["decision"] == Decision.READY_FOR_AUTHORIZED_WORKFLOW.value, out["reasons"]
