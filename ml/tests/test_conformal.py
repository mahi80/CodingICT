"""Confidence sets by split conformal prediction (conformal.py)."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codingict import api, conformal
from codingict.graph import Workspace
from codingict.synth import generate

MODELS = Path(__file__).resolve().parents[2] / "artifacts" / "models"


def test_the_quantile_is_the_finite_sample_one():
    assert conformal.quantile([0.1, 0.2, 0.3, 0.4], 0.5) == 0.3          # ceil(5 * 0.5) = 3rd smallest
    assert conformal.quantile([0.5], 0.1) == 0.5                          # never past the largest
    with pytest.raises(ValueError):
        conformal.quantile([], 0.1)


@pytest.fixture(scope="module")
def ws(tmp_path_factory):
    root = tmp_path_factory.mktemp("conformal")
    shutil.copytree(MODELS, root / "models")
    return Workspace(root)


def test_synthetic_calibration_reaches_its_coverage_on_new_notes(ws):
    cal = conformal.calibrate(ws, alpha=0.1, synthetic_notes=400)
    assert cal["source"] == "synthetic" and "synthetic" in cal["note"] and cal["coverage"] == 0.9
    assert json.loads((ws.root / "conformal" / f"{cal['model']}.json").read_text())["qhat"] == cal["qhat"]
    encs = generate(300, seed=4242)
    scores = conformal.scores_for(ws.pipeline(None), [e.text for e in encs], [list(e.codes) for e in encs])
    covered = sum(s <= cal["qhat"] for s in scores) / len(scores)
    assert covered >= 0.86, covered                                       # 0.9 in expectation; room for a finite sample


def test_the_set_marks_what_was_not_proposed_and_never_changes_the_claim(ws):
    cal = conformal.load(ws.root, ws.resolve(None)) or conformal.calibrate(ws, synthetic_notes=200)
    view = {"result": {"codes": [{"code": "E10.9"}], "candidates": [
        {"code": "E10.9", "title": "t", "confidence": 0.98}, {"code": "Z79.4", "title": "t", "confidence": 0.97},
        {"code": "I10", "title": "t", "confidence": 0.01}]}}
    out = conformal.set_for(view, {**cal, "probability_floor": 0.36})
    assert [c["code"] for c in out["codes"]] == ["E10.9", "Z79.4"] and out["not_proposed"] == ["Z79.4"]
    assert view["result"]["codes"] == [{"code": "E10.9"}]                # nothing added to the claim
    assert "incomplete" in conformal.set_for(view, {**cal, "probability_floor": 0.01})


def test_coders_decisions_are_used_once_there_are_enough(ws, monkeypatch):
    texts = [e.text for e in generate(5, seed=9)]
    monkeypatch.setattr(conformal, "_reviewed", lambda w, limit=5000: (texts * 60, [["E11.9"]] * 300))
    cal = conformal.calibrate(ws)
    assert cal["source"] == "reviews" and cal["reviewed_codes_available"] == 300 and "coders" in cal["note"]
    monkeypatch.setattr(conformal, "_reviewed", lambda w, limit=5000: (texts, [["E11.9"]] * 5))
    assert conformal.calibrate(ws, synthetic_notes=100)["source"] == "synthetic"


def test_reviewed_reads_approvals_and_corrections_only(ws):
    flow = ws.get_flow("autonomous-coding")
    next(n for n in flow["nodes"] if n["type"] == "route.automl")["config"]["threshold"] = 1.01   # nothing auto-codes
    ws.save_flow({**flow, "id": "always-review", "name": "Always review"})
    texts = [e.text for e in generate(3, seed=31)]
    a, b, q = (ws.submit(t, "always-review")["encounter_id"] for t in texts)
    ws.review(a, "edit", codes=["I10"], reason="model_error", reviewer="coder@x")
    proposed = [c["code"] for c in (ws.view(b)["result"] or {}).get("codes") or []]
    ws.review(b, "approve", reviewer="coder@x")
    ws.review(q, "reject", note="Which side?", reviewer="coder@x")
    got_texts, truths = conformal._reviewed(ws)
    assert ["I10"] in truths and (not proposed or proposed in truths)
    assert texts[2] not in got_texts                                     # a query sent is no decision about the codes


def test_the_endpoints(ws, monkeypatch):
    monkeypatch.setattr(api, "ws", lambda *a, **k: ws)
    c = TestClient(api.app)
    eid = ws.submit(generate(1, seed=55)[0].text, "autonomous-coding")["encounter_id"]
    shutil.rmtree(ws.root / "conformal", ignore_errors=True)
    assert c.get(f"/encounters/{eid}/confidence-set").json()["calibrated"] is False
    assert c.post("/conformal/calibrate", json={"coverage": 0.9}).json()["coverage"] == 0.9
    got = c.get(f"/encounters/{eid}/confidence-set").json()
    assert got["calibrated"] is True and got["coverage"] == 0.9 and isinstance(got["codes"], list)
    assert c.get("/conformal").json()["calibration"]["source"] == "synthetic"
    assert c.get("/encounters/nope/confidence-set").status_code == 404
    assert c.post("/conformal/calibrate", json={"coverage": 0.2}).status_code == 422


def test_only_an_admin_calibrates(ws, monkeypatch):
    monkeypatch.setattr(api, "ws", lambda *a, **k: ws)
    monkeypatch.setattr(api, "BACKEND_TOKEN", "t")
    monkeypatch.setattr(api, "ARTIFACTS", ws.root)
    monkeypatch.setenv("ADMIN_EMAILS", "boss@x.test")
    monkeypatch.setenv("APPROVED_EMAILS", "coder@x.test")
    monkeypatch.setenv("ADMINS_CAN_CODE", "0")
    api.users.cache_clear()
    c = TestClient(api.app)
    for e in ("boss@x.test", "coder@x.test"):
        c.post("/auth/users/login", headers={"x-backend-token": "t"}, json={"email": e, "name": e, "provider": "google",
                                                                           "email_verified": True})
    coder = {"x-backend-token": "t", "x-user-email": "coder@x.test"}
    assert c.post("/conformal/calibrate", headers=coder, json={"coverage": 0.9}).status_code == 403
    assert c.get("/conformal", headers=coder).status_code == 200
    boss = {"x-backend-token": "t", "x-user-email": "boss@x.test"}
    assert c.post("/conformal/calibrate", headers=boss, json={"coverage": 0.9}).status_code == 200
    api.users.cache_clear()
