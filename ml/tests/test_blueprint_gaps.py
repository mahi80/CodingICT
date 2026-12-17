"""Blueprint Appendix B scenarios that had no test yet: T-005, T-007, T-009, T-012, T-013, T-014."""
import numpy as np
import pytest
from fastapi.testclient import TestClient

from codingict import api, cptdata, kgraph, llm as llm_mod, tenant
from test_pipeline import pipe  # noqa: F401

NOTE = ("CHIEF COMPLAINT: follow-up\nHPI: Stable on treatment.\n"
        "ASSESSMENT AND PLAN:\n1. Essential hypertension - stable. Continue lisinopril 10 mg daily. Recheck in 3 months.")


def test_T005_ontology_relation_is_not_patient_evidence():
    """A code's parents and Excludes1 links live in the ontology graph; the encounter graph holds only what the note supports."""
    view = {"encounter_id": "e1", "result": {"codes": [{"code": "E11.9", "title": "t", "source": "model", "confidence": 0.9, "evidence": []}]}}
    g = kgraph.evidence_graph(view)
    ids = {n["id"] for n in g["nodes"]}
    assert ids == {"note", "E11.9"}                      # no parent E11, no sibling E10.9, no chapter node
    assert not any(e["rel"] == "SUPPORTS" for e in g["edges"])  # no evidence span, so nothing supports the code


def test_T007_cross_tenant_access_is_denied(pipe, tmp_path, monkeypatch):  # noqa: F811
    from test_pipeline import _workspace
    p, _ = pipe
    _workspace(p, tmp_path)
    monkeypatch.setenv("MULTI_TENANT", "1")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "DEFAULT_MODEL", "test")
    api.ws.cache_clear()
    try:
        c = TestClient(api.app)
        a, b = {"x-user-email": "u@alpha.com"}, {"x-user-email": "u@beta.com"}
        eid = c.post("/encounters", json={"text": NOTE}, headers=a).json()["encounter_id"]
        assert c.get(f"/encounters/{eid}", headers=a).status_code == 200
        assert c.get(f"/encounters/{eid}", headers=b).status_code == 404
        r = c.get(f"/encounters/{eid}/audit", headers=b)
        assert r.status_code in (403, 404) or not r.json()      # beta sees none of alpha's audit trail
        assert [i["encounter_id"] for i in c.get("/encounters", headers=b).json()["items"]] == []
        assert c.get("/encounters", headers=b).json()["stats"] == {}
        assert c.get("/encounters").status_code == 401           # no tenant header at all
        # Every other read/action on alpha's encounter is denied for beta, including review and claims.
        for path in (f"/encounters/{eid}/graph", f"/encounters/{eid}/claim/fhir",
                     f"/encounters/{eid}/claim/x12", f"/encounters/{eid}/edits/replay"):
            assert c.get(path, headers=b).status_code == 404, path
        assert c.post(f"/encounters/{eid}/review", json={"action": "approve"}, headers=b).status_code in (403, 404)
        # Flows live in per-tenant object storage, and the tenant workspace cache is keyed by tenant.
        flow = {"name": "Alpha private flow", "description": "", "settings": {},
                "nodes": [{"id": "note", "type": "input.note", "position": {"x": 0, "y": 0}, "config": {}}],
                "edges": []}
        fid = c.post("/flows", json=flow, headers=a).json()["flow"]["id"]
        assert c.get(f"/flows/{fid}", headers=a).status_code == 200
        assert c.get(f"/flows/{fid}", headers=b).status_code == 404
        assert fid not in {f["id"] for f in c.get("/flows", headers=b).json()}
        assert (tmp_path / "tenants" / "alpha-com" / "flows" / f"{fid}.json").exists()
        assert not (tmp_path / "tenants" / "beta-com" / "flows" / f"{fid}.json").exists()
        assert api._tenant_ws("alpha-com") is not api._tenant_ws("beta-com")
        assert api._tenant_ws("alpha-com") is api._tenant_ws("alpha-com")
    finally:
        api.ws.cache_clear()


def test_T009_model_timeout_goes_to_a_human(monkeypatch):
    from codingict.flow import PALETTE

    def boom(*a, **k):
        raise llm_mod.LLMError("cannot reach: timed out")
    monkeypatch.setattr(llm_mod, "chat", boom)
    s = {"text": NOTE, "rules": {"codes": ["I10"]}, "em": "99213", "result": {"decision": "auto", "reasons": [], "codes": []}}
    out = PALETTE["llm.review"].run(s, {"provider": "ollama"}, None)
    assert out["_port"] == "disagree" and out["result"]["decision"] == "review"
    assert "unavailable" in out["result"]["reasons"][-1].lower() or "unavailable" in str(out["llm"])


def test_T012_rare_codes_are_reported_per_code(pipe):  # noqa: F811
    from codingict.train import evaluate_claims
    p, encs = pipe
    sample = encs[:60]
    a = p.assemble_batch([e.text for e in sample])
    rep = evaluate_claims(p, sample, a, sorted({c for e in sample for c in e.codes}), 0.9, True)
    pc = rep["per_code"]
    assert pc and all({"code", "support", "precision", "recall", "f1"} <= set(r) for r in pc)
    assert pc == sorted(pc, key=lambda r: -r["support"])  # rare codes appear at the end with their own small support


def test_T013_conflicting_models_escalate(pipe):  # noqa: F811
    p, _ = pipe
    n = len(p.labels)
    pt, pb = np.zeros(n), np.zeros(n)
    pt[0] = 0.9                                            # transformer says yes, TF-IDF says no
    assert p.disagreement(pt, pb) == [p.labels[0]]
    assert p.disagreement(pt, pt) == []


def test_T014_cpt_without_licence_is_unknown_not_assumed(monkeypatch, tmp_path):
    monkeypatch.setattr(cptdata.refdata, "ROOT", tmp_path)
    cptdata.table.cache_clear()
    try:
        assert cptdata.status()["licensed_file_loaded"] is False
        assert cptdata.is_valid("27447") is None           # cannot say, so it is not treated as valid
        assert cptdata.is_valid("99213") is True           # built-in E/M set only
    finally:
        cptdata.table.cache_clear()


def test_T014_cpt_data_can_never_be_committed():
    import pathlib
    gi = (pathlib.Path(__file__).resolve().parents[2] / ".gitignore").read_text()
    assert "data/reference/cpt/" in gi
