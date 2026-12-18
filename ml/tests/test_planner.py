"""Plan §4.3: the LLM proposes a typed plan; code builds every input, keeps the deterministic plan as the floor and
falls back to it on any failure. The LLM never sees the note."""
from __future__ import annotations

import json

import pytest

from codingict import llm
from codingict.intelligence import planner
from codingict.intelligence.orchestrator import check_encounter, plan_for_encounter

ALL = {"read", "encounters:write"}
NOTE = "ASSESSMENT: essential hypertension, stable. Type 2 diabetes with CKD stage 3. Denies chest pain."


def _view():
    return {"encounter_id": "enc-1", "status": "pending_review", "text": NOTE, "result": {
        "codes": [{"code": "I10", "title": "Essential (primary) hypertension",
                   "evidence": [{"start": 12, "end": 34, "text": "essential hypertension"}]},
                  {"code": "E11.22", "title": "Type 2 diabetes mellitus with diabetic CKD",
                   "evidence": [{"start": 44, "end": 81, "text": "Type 2 diabetes with CKD stage 3"}]}],
        "llm": {"agree": False, "unsupported_codes": ["I10"], "missing_codes": ["I12.9"]}}}


@pytest.fixture
def fake_llm(monkeypatch):
    sent: list = []
    answer: dict = {"text": "{}"}

    def chat(messages, settings, json_mode=True):
        sent.append(messages)
        if isinstance(answer["text"], Exception):
            raise answer["text"]
        return answer["text"]
    monkeypatch.setenv("CODINGICT_LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key-not-real")
    monkeypatch.setattr(llm, "chat", chat)
    return sent, answer


def test_rules_is_the_default_and_makes_no_llm_call(fake_llm, monkeypatch):
    sent, _ = fake_llm
    monkeypatch.delenv("CODINGICT_PLANNER", raising=False)
    steps, info = planner.plan(_view(), "2026-12-01", "US")
    assert info["mode"] == "rules" and sent == []
    assert [s.tool for s in steps] == [s.tool for s in plan_for_encounter(_view(), "2026-12-01", "US")]


def test_llm_orders_adds_guidance_and_cannot_drop_required_checks(fake_llm):
    sent, answer = fake_llm
    answer["text"] = json.dumps({"intent": "verify hypertension and diabetes coding", "steps": [
        {"tool": "llm_objection_verifier", "codes": [], "why": "the second opinion disputes I10"},
        {"tool": "coding_guideline_retrieval", "codes": ["I10", "I12.9"], "why": "hypertension with CKD"},
        {"tool": "evidence_check", "codes": ["I10"], "why": "the disputed code"}]})
    steps, info = planner.plan(_view(), "2026-12-01", "US", mode="llm")
    tools = [(s.tool, s.input.get("code") or "") for s in steps]
    assert tools[:3] == [("llm_objection_verifier", ""), ("coding_guideline_retrieval", ""), ("evidence_check", "I10")]
    floor = plan_for_encounter(_view(), "2026-12-01", "US")
    assert all(any(s.tool == f.tool and s.input == f.input for s in steps) for f in floor if f.required)
    g = steps[1]
    assert g.required is False and "I10" in g.input["query"] and g.input["service_date"] == "2026-12-01"
    assert any("I12.9 is not on this encounter" in n for n in info["notes"])
    assert any("required, added back" in n for n in info["notes"])
    assert info["mode"] == "llm" and info["intent"].startswith("verify")
    assert NOTE not in json.dumps(sent) and "Denies chest pain" not in json.dumps(sent)


@pytest.mark.parametrize("bad", ['{"steps": [{"tool": "send_claim", "codes": ["I10"]}]}', "not json at all",
                                 '{"steps": "all of them"}'])
def test_an_answer_outside_the_schema_falls_back_to_the_rules(fake_llm, bad):
    _, answer = fake_llm
    answer["text"] = bad
    steps, info = planner.plan(_view(), "2026-12-01", "US", mode="llm")
    assert info["mode"] == "rules" and info["fallback"]
    assert [s.tool for s in steps] == [s.tool for s in plan_for_encounter(_view(), "2026-12-01", "US")]


def test_an_llm_error_or_no_llm_falls_back(fake_llm, monkeypatch):
    _, answer = fake_llm
    answer["text"] = llm.LLMError("upstream 502")
    assert planner.plan(_view(), None, "US", mode="llm")[1]["fallback"].startswith("LLMError")
    monkeypatch.setenv("CODINGICT_LLM_PROVIDER", "none")
    assert planner.plan(_view(), None, "US", mode="llm")[1]["fallback"] == "no LLM is configured"


def test_check_encounter_records_the_planner_and_the_decision_is_unchanged(fake_llm):
    _, answer = fake_llm
    answer["text"] = json.dumps({"intent": "x", "steps": [{"tool": "evidence_check", "codes": ["E11.22"]}]})
    a = check_encounter(_view(), actor="a@x", permissions=ALL, market="US", date_of_service="2026-12-01",
                        planner="llm")
    b = check_encounter(_view(), actor="a@x", permissions=ALL, market="US", date_of_service="2026-12-01",
                        planner="rules")
    assert a["planner"]["mode"] == "llm" and b["planner"]["mode"] == "rules"
    assert a["decision"] == b["decision"]
    assert a["trace"].to_dict()["planner"]["mode"] == "llm"
