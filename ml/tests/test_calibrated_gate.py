"""QA-calibrated per-family auto-coding gate, LLM second opinion and charge cap."""

import json

import numpy as np
import pytest
from pydantic import ValidationError

from codingict import llm as llm_mod
from codingict.pipeline import CodingPipeline
from codingict.router import (DEFAULT_CHARGE_CAP, Router, audit_families, calibrate_families,
                              code_family, load_qa_audits)
from codingict.rules import RulesResult
from test_pipeline import _workspace, pipe  # noqa: F401  (fixture reuse)


class FixedRouter(Router):
    def __init__(self, value: float, **kw):
        super().__init__(model=None, **kw)
        self._value = value

    def score(self, rows):
        return np.array([self._value] * len(rows), dtype=float)


def _pipe(router: Router | None) -> CodingPipeline:
    p = object.__new__(CodingPipeline)
    p.labels = ["I10", "E11.9", "J45.909"]
    p.threshold = 0.5
    p.router = router
    return p


def _route(p: CodingPipeline, codes: list[str], **kw) -> dict:
    rules = RulesResult(codes=list(codes), audit=[], flags=[])
    probs = np.array([0.9, 0.1, 0.1])
    feats = {"oov_rate": 0.0}
    return p.route(probs, rules, feats, text="note", **kw)


def _qa_records():
    recs = []
    for _ in range(10):
        recs.append({"router_score": 0.9, "proposed_codes": ["E11.22"], "final_codes": ["E11.22"]})
    for _ in range(7):
        recs.append({"router_score": 0.5, "proposed_codes": ["E11.22"], "final_codes": ["E11.9"]})
    for _ in range(3):
        recs.append({"router_score": 0.5, "proposed_codes": ["E11.22"], "final_codes": ["E11.22"]})
    for _ in range(3):
        recs.append({"router_score": 0.9, "proposed_codes": ["I10"], "final_codes": ["I10"]})
    for _ in range(12):
        recs.append({"router_score": 0.8, "proposed_codes": ["J45.909"], "final_codes": []})
    return recs


def test_code_family():
    assert code_family("E11.22") == "E11"
    assert code_family("e11.22") == "E11"
    assert code_family("I10") == "I10"


def test_audit_families_splits_outcomes_by_family():
    score, out = audit_families({"router_score": 0.8, "proposed_codes": ["E11.22", "I10"],
                                 "final_codes": ["E11.22", "I10"]})
    assert score == 0.8 and out == {"E11": True, "I10": True}
    _, out = audit_families({"router_score": 0.8, "proposed_codes": ["E11.22", "I10"],
                             "final_codes": ["E11.22"]})
    assert out == {"E11": True, "I10": False}
    _, out = audit_families({"router_score": "0.7", "proposed_codes": [{"code": "E11.22"}],
                             "family_results": {"E11": False}})
    assert out == {"E11": False}
    _, out = audit_families({"score": 0.6, "proposed_codes": ["I10", "J45.909"], "family_errors": ["J45"]})
    assert out == {"I10": True, "J45": False}


def test_load_qa_audits_jsonl_and_json(tmp_path):
    recs = [{"router_score": 0.9, "proposed_codes": ["I10"], "correct": True}]
    jl = tmp_path / "audits.jsonl"
    jl.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    assert load_qa_audits(jl) == recs
    js = tmp_path / "audits.json"
    js.write_text(json.dumps({"records": recs}))
    assert load_qa_audits(js) == recs


def test_calibrate_families_from_qa_audits():
    cal = calibrate_families(_qa_records(), target_precision=0.98, min_audits=10, min_auto=10)
    fams = cal["families"]
    assert cal["source"] == "qa_audits" and cal["target_precision"] == 0.98
    assert fams["E11"]["status"] == "calibrated"
    assert fams["E11"]["threshold"] == pytest.approx(0.9)
    assert fams["E11"]["n_auto"] == 10 and fams["E11"]["auto_precision"] == pytest.approx(1.0)
    assert fams["E11"]["auto_precision_lower_95"] is not None
    assert fams["I10"]["status"] == "insufficient_audits" and fams["I10"]["threshold"] == 1.01
    assert fams["J45"]["status"] == "no_safe_threshold" and fams["J45"]["threshold"] == 1.01


def test_router_calibration_save_load(tmp_path):
    r = FixedRouter(0.95, threshold=0.8, charge_cap=2500)
    cal = r.calibrate_from_qa(_qa_records(), target_precision=0.98, min_audits=10, min_auto=10)
    assert r.family_thresholds == {"E11": 0.9, "I10": 1.01, "J45": 1.01}
    # saving pickles the estimator; a model-less router is enough to round-trip the metadata
    r.save(tmp_path)
    back = Router.load(tmp_path)
    assert back.charge_cap == 2500
    assert back.family_thresholds == r.family_thresholds
    assert back.family_calibration == cal
    assert back.calibration_active()


def test_family_gate_accepts_calibrated_family_and_fails_closed_otherwise():
    r = FixedRouter(0.95, threshold=0.8, family_thresholds={"E11": 0.9})
    p = _pipe(r)
    ok = _route(p, ["E11.22"])
    assert ok["decision"] == "auto" and ok["family_thresholds"] == {"E11": 0.9}
    unknown = _route(p, ["I10"])
    assert unknown["decision"] == "review"
    assert any("no QA calibration" in x for x in unknown["reasons"])
    mixed = _route(p, ["E11.22", "I10"])
    assert mixed["decision"] == "review"
    assert mixed["router_threshold"] == pytest.approx(1.01)
    no_codes = _route(p, [])
    assert no_codes["decision"] == "review"
    assert any("No code family" in x for x in no_codes["reasons"])


def test_family_gate_rejects_score_below_family_threshold_even_when_global_passes():
    p = _pipe(FixedRouter(0.95, threshold=0.5, family_thresholds={"E11": 0.99}))
    out = _route(p, ["E11.22"])
    assert out["decision"] == "review"
    assert any("calibrated bar 0.99 for code family E11" in x for x in out["reasons"])


def test_calibration_with_no_audits_fails_closed():
    r = FixedRouter(0.99, threshold=0.5)
    r.calibrate_from_qa([], target_precision=0.98)
    assert r.calibration_active()
    out = _route(_pipe(r), ["E11.22"])
    assert out["decision"] == "review" and out["router_threshold"] == pytest.approx(1.01)


def test_legacy_uncalibrated_router_keeps_global_threshold():
    p = _pipe(FixedRouter(0.95, threshold=0.8))
    assert _route(p, ["E11.22"])["decision"] == "auto"


def test_charge_cap_blocks_high_value_autocoding():
    r = FixedRouter(0.99, threshold=0.5, charge_cap=1000)
    p = _pipe(r)
    over = _route(p, ["I10"], charge=1500)
    assert over["decision"] == "review" and over["charge_cap"] == 1000
    assert any("above auto-coding cap" in x for x in over["reasons"])
    at_cap = _route(p, ["I10"], charge=1000)
    assert at_cap["decision"] == "auto" and at_cap["charge"] == 1000
    assert _route(p, ["I10"], charge=0)["decision"] == "auto"
    assert _route(p, ["I10"])["decision"] == "auto"
    override = _route(p, ["I10"], charge=800, charge_cap=500)
    assert override["decision"] == "review" and override["charge_cap"] == 500
    assert _route(p, ["I10"], charge=-1)["decision"] == "review"
    assert _route(p, ["I10"], charge=float("nan"))["decision"] == "review"
    assert DEFAULT_CHARGE_CAP > 0


def test_llm_second_opinion_must_agree_before_auto():
    p = _pipe(FixedRouter(0.99, threshold=0.5))
    assert _route(p, ["I10"], require_llm=True)["decision"] == "review"
    disagree = _route(p, ["I10"], require_llm=True, llm={"agree": False, "rationale": "missing E11.22"})
    assert disagree["decision"] == "review"
    assert any("LLM second opinion did not agree" in x for x in disagree["reasons"])
    errored = _route(p, ["I10"], require_llm=True, llm={"agree": True, "error": "timed out"})
    assert errored["decision"] == "review"
    agree = _route(p, ["I10"], require_llm=True, llm={"agree": True, "confidence": 0.9})
    assert agree["decision"] == "auto" and agree["llm_required"] is True


def test_workspace_rejects_invalid_charge(pipe, tmp_path):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    for bad in (-1, float("nan"), float("inf"), True, "100"):
        with pytest.raises(ValueError):
            ws.submit(encs[0].text, "autonomous-coding", charge=bad)


def _fake_review(agree):
    def fake(note, codes, em, settings):
        return {"agree": agree, "confidence": 0.9, "em_agree": agree, "suggested_em": em,
                "missing_codes": [] if agree else ["I10"], "unsupported_codes": [],
                "rationale": "fake", "provider": "fake", "model": "fake"}
    return fake


def _autonomous_with_threshold(ws, value=0.0):
    flow = ws.get_flow("autonomous-coding")
    route = next(n for n in flow["nodes"] if n["type"] == "route.automl")
    route["config"]["threshold"] = value
    ws.save_flow(flow)
    return flow


def test_autonomous_flow_requires_llm_agreement(pipe, tmp_path, monkeypatch):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    flow = ws.get_flow("autonomous-coding")
    assert any(n["type"] == "llm.review" for n in flow["nodes"])
    _autonomous_with_threshold(ws)

    monkeypatch.setattr(llm_mod, "review_codes", _fake_review(True))
    out = ws.submit(encs[0].text, "autonomous-coding")
    trace = [t["node"] for t in out["trace"]]
    assert "llm" in trace and out["status"] == "finalized" and out["claim"]["source"] == "autonomous"
    assert next(t for t in out["trace"] if t["node"] == "llm")["port"] == "agree"

    monkeypatch.setattr(llm_mod, "review_codes", _fake_review(False))
    out2 = ws.submit(encs[0].text, "autonomous-coding")
    assert out2["status"] == "pending_review"
    assert next(t for t in out2["trace"] if t["node"] == "llm")["port"] == "disagree"


def test_flow_without_llm_step_fails_closed(pipe, tmp_path, monkeypatch):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    flow = _autonomous_with_threshold(ws)
    flow["nodes"] = [n for n in flow["nodes"] if n["id"] != "llm"]
    flow["edges"] = [e for e in flow["edges"] if "llm" not in (e["source"], e["target"])]
    flow["edges"].append({"id": "router-auto-claim", "source": "router", "sourceHandle": "auto", "target": "claim"})
    assert not [e for e in ws.save_flow(flow)["problems"] if e["level"] == "error"]
    monkeypatch.setattr(llm_mod, "review_codes", _fake_review(True))
    out = ws.submit(encs[0].text, "autonomous-coding")
    assert out["status"] == "pending_review"
    assert any("LLM second opinion required" in r for r in out["result"]["reasons"])


def test_high_charge_goes_to_review_in_flow(pipe, tmp_path, monkeypatch):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    _autonomous_with_threshold(ws)
    monkeypatch.setattr(llm_mod, "review_codes", _fake_review(True))
    out = ws.submit(encs[0].text, "autonomous-coding", charge=6000)
    assert out["status"] == "pending_review"
    assert any("above auto-coding cap" in r for r in out["result"]["reasons"])
    assert "llm" not in [t["node"] for t in out["trace"]]
    ok = ws.submit(encs[0].text, "autonomous-coding", charge=4999)
    assert ok["status"] == "finalized" and ok["claim"]["source"] == "autonomous"


def test_api_run_request_charge_validation_and_forwarding(monkeypatch):
    from codingict import api

    req = api.RunRequest(text="x" * 30, charge=125.5)
    assert req.charge == 125.5
    assert api.RunRequest(text="x" * 30).charge is None
    with pytest.raises(ValidationError):
        api.RunRequest(text="x" * 30, charge=-1)
    with pytest.raises(ValidationError):
        api.RunRequest(text="x" * 30, charge=float("nan"))

    captured = {}

    class FakeWS:
        def submit(self, *args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs
            return {"status": "finalized"}

    monkeypatch.setattr(api, "ws", lambda: FakeWS())
    out = api.run_encounter(api.RunRequest(text="x" * 30, charge=125.5, payer="none"), None)
    assert out["status"] == "finalized" and captured["args"][-1] == 125.5
    assert "latency_ms" in out
