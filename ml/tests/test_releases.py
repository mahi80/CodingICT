"""Milestone 9: shadow comparison on coder-verified cases, approved promotion by a second person, a release ledger
with fingerprints, and rollback that checks the files still match what was released."""
from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codingict import api, releases
from codingict.graph import Workspace

ART = Path(__file__).resolve().parents[2] / "artifacts" / "models" / "synthetic-v1"
NOTES = ["Type 2 diabetes mellitus without complications, on metformin. Essential hypertension, controlled.",
         "Essential hypertension. Hyperlipidemia on atorvastatin. Follow-up in 3 months.",
         "Type 2 diabetes with diabetic chronic kidney disease, CKD stage 3. Hypertension.",
         "Asthma, mild intermittent, stable on albuterol as needed."]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    (tmp_path / "models").mkdir()
    shutil.copytree(ART, tmp_path / "models" / "synthetic-v1")
    monkeypatch.setenv("CODINGICT_SHADOW_MIN", "3")
    monkeypatch.delenv("CODINGICT_PROMOTION", raising=False)
    ws = Workspace(tmp_path)
    return ws, tmp_path


def _candidate(root: Path, name: str = "synthetic-v1-rl1") -> Path:
    d = root / "models" / name
    shutil.copytree(root / "models" / "synthetic-v1", d)
    return d


def _verified(ws: Workspace, notes=NOTES, wrong: bool = False) -> None:
    """Coder-approved encounters recorded after the candidate was trained; gold = what the live model codes."""
    live = ws.pipeline(ws.champion())
    with ws.feedback_path.open("a") as f:
        for i, t in enumerate(notes):
            r = live.code(t)
            codes = [c["code"] for c in r["codes"]]
            em = r["em"]["code"] if isinstance(r.get("em"), dict) else r.get("em")
            f.write(json.dumps({"encounter_id": f"e{i}", "text": t, "final_codes": ["Z00.00"] if wrong else codes,
                                "final_em": em, "action": "approve", "ts": time.time() + 5}) + "\n")


def test_shadow_compares_both_models_on_verified_cases_only(env):
    ws, root = env
    _candidate(root)
    _verified(ws)
    with ws.feedback_path.open("a") as f:  # a rejected review and an old record are not used
        f.write(json.dumps({"text": NOTES[0], "final_codes": [], "action": "reject", "ts": time.time() + 5}) + "\n")
        f.write(json.dumps({"text": NOTES[0], "final_codes": [], "action": "approve", "ts": 1}) + "\n")
    rep = releases.shadow(ws, "synthetic-v1-rl1")
    assert rep["cases"] == len(NOTES) and rep["live"] == "synthetic-v1"
    assert rep["candidate_correct"] == rep["live_correct"] == len(NOTES) and rep["agreement"] == 1.0
    assert rep["verdict"] == "eligible" and rep["candidate_fingerprint"] == rep["live_fingerprint"]
    assert json.loads((root / "models" / "synthetic-v1-rl1" / "shadow.json").read_text())["cases"] == len(NOTES)


def test_promotion_needs_nomination_shadow_and_a_second_person(env):
    ws, root = env
    _candidate(root)
    with pytest.raises(releases.ReleaseError, match="not been nominated"):
        releases.approve(ws, "synthetic-v1-rl1", "lead@x", "")
    releases.nominate(ws, "synthetic-v1-rl1", "ml@x", "better on cardiology")
    with pytest.raises(releases.ReleaseError, match="cannot approve"):
        releases.approve(ws, "synthetic-v1-rl1", "ML@x", "")
    with pytest.raises(releases.ReleaseError, match="shadow comparison first"):
        releases.approve(ws, "synthetic-v1-rl1", "lead@x", "")
    _verified(ws, NOTES[:2])
    releases.shadow(ws, "synthetic-v1-rl1")
    with pytest.raises(releases.ReleaseError, match="not enough cases"):
        releases.approve(ws, "synthetic-v1-rl1", "lead@x", "")
    _verified(ws, NOTES[2:])
    releases.shadow(ws, "synthetic-v1-rl1")
    e = releases.approve(ws, "synthetic-v1-rl1", "lead@x", "shadow clean")
    assert ws.champion() == "synthetic-v1-rl1"
    assert e["action"] == "promoted" and e["by"] == "ml@x" and e["approved_by"] == "lead@x"
    assert e["previous"] == "synthetic-v1" and e["fingerprint"] and e["evidence"]["cases"] == len(NOTES)
    assert releases.status(ws)["pending"] == []


def test_changed_files_after_nomination_block_approval(env):
    ws, root = env
    d = _candidate(root)
    releases.nominate(ws, "synthetic-v1-rl1", "ml@x", "x")
    _verified(ws)
    releases.shadow(ws, "synthetic-v1-rl1")
    m = d / "model" / "artifact.json"
    m.write_text(m.read_text().replace("}", ' }', 1))
    with pytest.raises(releases.ReleaseError, match="changed after it was nominated"):
        releases.approve(ws, "synthetic-v1-rl1", "lead@x", "")


def test_a_worse_candidate_is_not_eligible():
    rep = {"cases": 30, "candidate_only_correct": 1, "live_only_correct": 4}
    assert releases._verdict(rep).startswith("worse than the live model")


def test_rollback_restores_the_previous_release_and_checks_its_files(env):
    ws, root = env
    first = releases.set_champion(ws.champion_path, root / "models" / "synthetic-v1", action="baseline",
                                  by="ops@x", reason="first release")
    _candidate(root)
    releases.set_champion(ws.champion_path, root / "models" / "synthetic-v1-rl1", action="promoted", by="ml@x",
                          approved_by="lead@x", reason="x")
    with pytest.raises(releases.ReleaseError, match="needs a reason"):
        releases.rollback(ws, "ops@x", " ")
    e = releases.rollback(ws, "ops@x", "coders report more corrections since the release")
    assert ws.champion() == "synthetic-v1" and e["action"] == "rolled_back"
    assert e["fingerprint"] == first["fingerprint"] and e["evidence"] == {"from": "synthetic-v1-rl1",
                                                                         "fingerprint_checked": True}
    # a release whose files were altered afterwards cannot be restored as released
    m = root / "models" / "synthetic-v1-rl1" / "model" / "artifact.json"
    m.write_text(m.read_text().replace("}", ' }', 1))
    with pytest.raises(releases.ReleaseError, match="no longer match"):
        releases.rollback(ws, "ops@x", "go forward again", to="synthetic-v1-rl1")
    assert [h["action"] for h in releases.history(root)] == ["baseline", "promoted", "rolled_back"]


def test_training_runs_only_nominate_in_approval_mode(env, monkeypatch):
    ws, root = env
    d = _candidate(root)
    msg = releases.gate_passed(ws.champion_path, d, "autolearn", "gate passed")
    assert "nominated" in msg and ws.champion() == "synthetic-v1"
    assert releases.status(ws)["pending"][0]["model"] == d.name
    monkeypatch.setenv("CODINGICT_PROMOTION", "auto")
    d2 = _candidate(root, "synthetic-v1-rl2")
    assert releases.gate_passed(ws.champion_path, d2, "autolearn", "gate passed") == "champion -> synthetic-v1-rl2"
    assert ws.champion() == "synthetic-v1-rl2" and releases.history(root)[-1]["action"] == "auto_promoted"


def test_api_admin_flow(env, monkeypatch, tmp_path):
    ws, root = env
    monkeypatch.setattr(api, "ARTIFACTS", root)
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    api.ws.cache_clear()
    monkeypatch.setattr(api, "ws", lambda: ws)
    _candidate(root)
    _verified(ws)
    c = TestClient(api.app)
    assert c.get("/releases").json()["mode"] == "approval"
    assert c.post("/releases/synthetic-v1-rl1/nominate", json={"note": "x"}, headers={"x-user-email": "a@x"}).status_code == 200
    assert c.post("/releases/synthetic-v1-rl1/shadow", headers={"x-user-email": "a@x"}).json()["verdict"] == "eligible"
    assert c.post("/releases/synthetic-v1-rl1/approve", json={}, headers={"x-user-email": "a@x"}).status_code == 409
    assert c.post("/releases/synthetic-v1-rl1/approve", json={}, headers={"x-user-email": "b@x"}).status_code == 200
    r = c.post("/releases/rollback", json={"reason": "drill"}, headers={"x-user-email": "b@x"})
    assert r.status_code == 200 and ws.champion() == "synthetic-v1"
    assert c.post("/releases/nope/shadow", headers={"x-user-email": "a@x"}).status_code == 404
