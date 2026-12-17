import json
from pathlib import Path

from codingict import demo

ROOT = Path(__file__).resolve().parents[2]


def test_case_file_is_synthetic_and_complete():
    spec = json.loads((ROOT / "data/demo/showcase/cases.json").read_text())
    assert "SYNTHETIC" in spec["_note"]
    kinds = {c["expect"] for c in spec["cases"]}
    assert kinds == {"auto", "review", "query", "e2e"}
    assert all(c["text"].strip() and c["title"] and c["story"] for c in spec["cases"])
    assert (ROOT / spec["bill"]["bill_file"]).exists() and (ROOT / "data/policies" / f"{spec['bill']['policy_id']}.json").exists()


def test_seed_with_the_shipped_model_matches_every_story(tmp_path, monkeypatch):
    """Runs the real shipped model, so this fails loudly if a retrain changes what the showcase shows."""
    from codingict import llm as llm_mod
    from codingict.graph import Workspace
    import shutil
    monkeypatch.setattr(llm_mod, "review_codes", lambda *a, **k: {
        "agree": True, "missing_codes": [], "unsupported_codes": [], "em_agree": True, "suggested_em": None,
        "confidence": 1.0, "rationale": "test second opinion agrees", "provider": "test", "model": "test"})
    shutil.copytree(ROOT / "artifacts/models/synthetic-v1", tmp_path / "models/synthetic-v1")
    ws = Workspace(tmp_path, default_model="synthetic-v1")
    m = demo.seed(ws)
    got = {c["key"]: (c["ok"], c["got"]) for c in m["cases"]}
    assert m["all_as_expected"], got
    by = {c["key"]: c for c in m["cases"]}
    assert by["documentation-query"]["status"] == "query_sent"
    assert by["bill-estimate"]["payable"] and by["bill-estimate"]["payable"] > 0
    first = {c["encounter_id"] for c in m["cases"]}
    m2 = demo.seed(ws)                                 # reset makes fresh encounters and keeps the old ones
    assert not first & {c["encounter_id"] for c in m2["cases"]}
    assert all(ws.view(e) is not None for e in first)
