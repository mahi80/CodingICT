from fastapi.testclient import TestClient

from pathlib import Path

from codingict import api, flow
from codingict.api import app
from codingict.flow_steps import text_quality


def _n(i, t):
    return {"id": i, "type": t, "position": {"x": 0, "y": 0}, "config": {}}


def _e(s, t, h="out"):
    return {"source": s, "target": t, "sourceHandle": h}


FLOW = {
    "name": "Steps test", "description": "", "settings": {},
    "nodes": [_n("note", "input.note"), _n("tf", "model.transformer"), _n("tfidf", "model.tfidf"),
              _n("ens", "model.ensemble"), _n("rules", "rules.icd10"), _n("em", "em.mdm"),
              _n("dq", "gate.doc_quality"), _n("look", "lookup.icd10cm"),
              _n("review", "review.human"), _n("claim", "output.claim")],
    "edges": [_e("note", "tf"), _e("tf", "tfidf"), _e("tfidf", "ens"), _e("ens", "rules"), _e("rules", "em"),
              _e("em", "dq"), _e("dq", "look", "ok"), _e("dq", "review", "poor"),
              _e("look", "claim", "pass"), _e("look", "review", "exception"), _e("review", "claim")],
}


def test_steps_are_in_the_palette():
    assert {"gate.doc_quality", "lookup.icd10cm"} <= set(flow.PALETTE)
    assert flow.PALETTE["gate.doc_quality"].outputs == ["ok", "poor"]
    assert flow.validate_flow(FLOW) == []


def test_text_quality_tells_a_chart_from_noise():
    good = text_quality("Assessment: acute bronchitis, cough and fever 3 days. Plan: rest, fluids. BP 120/80, E11.22")
    noise = text_quality("x7#@ !!~~ ##$% ^&* qzxv ;;;; 0o0o")
    assert good["wordlike_share"] > 0.8 and noise["wordlike_share"] < 0.4


def test_readable_note_passes_and_noise_goes_to_a_coder(monkeypatch):
    # another test may have left the cached workspace pointing at a temp folder
    monkeypatch.setattr(api, "ARTIFACTS", Path(api.__file__).resolve().parents[2] / "artifacts")
    api.ws.cache_clear()
    c = TestClient(app)
    fid = c.post("/flows", json=FLOW).json()["flow"]["id"]
    try:
        sample = ("Assessment: type 2 diabetes mellitus without complications, essential hypertension. "
                  "Plan: continue metformin and lisinopril, recheck A1c in three months.")
        ok = c.post("/encounters", json={"text": sample, "flow_id": fid}).json()
        assert "trace" in ok, ok
        ports = {t["node"]: t["port"] for t in ok["trace"]}
        assert ports["dq"] == "ok" and ports["look"] in ("pass", "exception")
        bad = c.post("/encounters", json={"text": "x7#@ !!~~ ##$% ^&* qzxv ;;;; 0o0o", "flow_id": fid}).json()
        assert bad["status"] == "pending_review"
        assert {t["node"]: t["port"] for t in bad["trace"]}["dq"] == "poor"
        assert any("Document quality" in r for r in bad["result"]["reasons"])
    finally:
        c.delete(f"/flows/{fid}")
        api.ws.cache_clear()
