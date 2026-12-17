import shutil
from pathlib import Path

from codingict import demo, preflight

ROOT = Path(__file__).resolve().parents[2]


def test_preflight_reports_every_check_and_turns_green_parts_green(tmp_path, monkeypatch):
    from codingict import llm as llm_mod
    from codingict.graph import Workspace
    for v in ("BILLING_WEBHOOK_URL", "OUTBOX_SIGNING_SECRET", "CODINGICT_OCR_LLM", "CODINGICT_LLM_PROVIDER"):
        monkeypatch.delenv(v, raising=False)
    monkeypatch.setattr(llm_mod, "review_codes", lambda *a, **k: {
        "agree": True, "missing_codes": [], "unsupported_codes": [], "em_agree": True, "suggested_em": None,
        "confidence": 1.0, "rationale": "test second opinion agrees", "provider": "test", "model": "test"})
    shutil.copytree(ROOT / "artifacts/models/synthetic-v1", tmp_path / "models/synthetic-v1")
    ws = Workspace(tmp_path, default_model="synthetic-v1")
    r = preflight.run(ws)
    lv = {c["check"]: c["level"] for c in r["checks"]}
    assert lv["Model"] == "green" and lv["Coding"] == "green" and lv["Bill estimate"] == "green"
    assert lv["Showcase"] == "amber" and lv["Send to billing"] == "amber"
    assert r["overall"] == "amber"
    demo.seed(ws)
    assert {c["check"]: c["level"] for c in preflight.run(ws)["checks"]}["Showcase"] == "green"


def test_a_broken_part_is_red_not_a_crash(tmp_path):
    from codingict.graph import Workspace
    ws = Workspace(tmp_path, default_model="missing-model")
    r = preflight.run(ws)
    assert r["overall"] == "red" and {c["check"]: c["level"] for c in r["checks"]}["Model"] == "red"
