"""Intelligence dashboard: every section computes from this workspace's records, says its source, and one failing
source does not blank the rest; measures without a source say so."""
from __future__ import annotations

import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from codingict import api, dashboard, demo
from codingict.graph import Workspace

MODELS = Path(__file__).resolve().parents[2] / "artifacts" / "models"


def _seeded(tmp_path):
    shutil.copytree(MODELS, tmp_path / "models")
    ws = Workspace(tmp_path)            # no market chosen: the showcase makes its US claims and its India claim
    demo.seed(ws)
    return ws


def test_every_section_has_a_source_and_figures_from_the_records(tmp_path):
    ws = _seeded(tmp_path)
    d = dashboard.compute(ws)
    for k in ("automation", "quality", "documentation", "us_claims", "india_claims", "model", "sources", "alerts"):
        assert "error" not in d[k], (k, d[k]) and d[k]["source"]
    assert d["automation"]["encounters"] == 5 and d["documentation"]["provider_queries_sent"] == 1
    assert d["us_claims"]["submitted"] == 2 and d["us_claims"]["denial_rate_pct"] == 50.0
    assert d["us_claims"]["appeal_success_pct"] is None and "not recorded" in d["us_claims"]["appeal_success_note"]
    assert d["india_claims"]["claims"] == 1
    assert d["model"]["live"] == "synthetic-v1" and d["model"]["promotion"] == "approval"
    assert "FY2027" in d["sources"]["icd10cm_editions_loaded"]
    assert d["sources"]["customer_setup"] == {"provider": 0, "payer": 0, "convention": 0}
    assert d["quality"]["assurance_store"] in ("file", "postgres") and d["quality"]["assurance_store_separated"] is False
    assert d["sources"]["customer_setup_fingerprint"] is None
    assert d["sources"]["database"] in ("sqlite", "postgres")
    assert d["revenue_opportunities"]["source"] == "not built"
    assert "Not a validated" in d["note"]


def test_one_failing_source_does_not_blank_the_dashboard(tmp_path, monkeypatch):
    ws = _seeded(tmp_path)

    def boom(*a):
        raise RuntimeError("database gone")
    monkeypatch.setattr(dashboard, "us_claims", boom)
    d = dashboard.compute(ws)
    assert d["us_claims"] == {"error": "RuntimeError: could not be computed"}
    assert "error" not in d["automation"] and "database gone" not in str(d)


def test_endpoint(tmp_path, monkeypatch):
    ws = _seeded(tmp_path)
    monkeypatch.setattr(api, "ws", lambda: ws)
    r = TestClient(api.app).get("/intelligence/dashboard")
    assert r.status_code == 200 and r.json()["automation"]["encounters"] == 5
