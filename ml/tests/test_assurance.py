"""Milestone 12: Intelligence Assurance re-verifies auto-coded claims from outside the coding path, keeps a
tamper-evident log, demotes failing code families, and only a person restores automation."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from test_pipeline import _workspace, pipe  # noqa: F401  (shared fixture)

from codingict import api
from codingict.assurance import (
    AssuranceStore,
    Controls,
    ReadOnlyWorkspace,
    TamperedError,
    forced_review,
    run_once,
)
from codingict.assurance.checks import reverify
from codingict.assurance.report import report

NOTE = "ASSESSMENT: essential hypertension, stable. Denies chest pain."


class FakeWS:
    """Finished, auto-coded encounters as the workspace would show them."""

    def __init__(self, root, cases):
        self.root, self.tenant, self.cases = root, "t", cases
        self.writes = []

    def encounters(self, status=None, queue=None, limit=200):
        return [{"encounter_id": k, "status": "finalized", "decision": "auto"} for k in self.cases]

    def view(self, eid):
        text, codes = self.cases[eid]
        return {"encounter_id": eid, "status": "finalized", "text": text,
                "result": {"codes": codes, "llm": {"agree": True}},
                "claim": {"source": "autonomous", "icd10": [{"code": c["code"]} for c in codes], "em": None}}

    def audit(self, eid):
        return [{"event_type": "EncounterReceived", "payload": {"date_of_service": "2026-12-01"}}]

    def submit(self, *a, **k):  # must never be reachable from assurance
        self.writes.append(a)


GOOD = [{"code": "I10", "evidence": [{"start": 12, "end": 34, "text": "essential hypertension"}]}]
NEGATED = [{"code": "R07.9", "evidence": [{"start": 44, "end": 61, "text": "Denies chest pain"}]}]


def test_store_is_hash_chained_and_detects_edits(tmp_path):
    s = AssuranceStore(tmp_path)
    s.append("reverified", {"encounter_id": "a", "findings": [], "codes": [], "hard": 0, "llm_disagreed": False})
    s.append("reverified", {"encounter_id": "b", "findings": [], "codes": [], "hard": 0, "llm_disagreed": False})
    assert s.verify()["entries"] == 2
    lines = s.path.read_text().splitlines()
    lines[0] = lines[0].replace('"a"', '"z"')
    s.path.write_text("\n".join(lines) + "\n")
    with pytest.raises(TamperedError, match="entry 1"):
        s.verify()


def test_read_only_view_blocks_every_write():
    ro = ReadOnlyWorkspace(FakeWS("/tmp", {}))
    with pytest.raises(AttributeError, match="read-only"):
        ro.submit("x")
    with pytest.raises(AttributeError):
        ro.root = "/elsewhere"


def test_a_good_claim_passes_and_is_checked_once(tmp_path):
    ws = FakeWS(tmp_path, {"e1": (NOTE, GOOD)})
    out = run_once(ws, "US")
    assert out["reverified"] == 1 and out["with_hard_findings"] == 0 and out["demoted"] == []
    assert run_once(ws, "US")["reverified"] == 0
    assert ws.writes == []


def test_a_negated_auto_coded_code_demotes_its_family_and_the_router_holds_it(tmp_path):
    ws = FakeWS(tmp_path, {"e1": (NOTE, GOOD), "e2": (NOTE, NEGATED)})
    out = run_once(ws, "US")
    assert out["with_hard_findings"] == 1 and out["demoted"] == ["R07"]
    f = next(e for e in AssuranceStore(tmp_path).entries("reverified") if e["encounter_id"] == "e2")["findings"]
    assert f[0]["rule"] == "negated" and f[0]["severity"] == "hard"
    assert "R07" in (forced_review(tmp_path, ["R07.9", "I10"]) or "")
    assert forced_review(tmp_path, ["I10"]) is None
    assert AssuranceStore(tmp_path).entries("demoted")[0]["family"] == "R07"


def test_enough_demoted_families_pause_the_whole_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("CODINGICT_ASSURANCE_TENANT_LIMIT", "2")
    c = Controls(tmp_path)
    c.demote("R07", "x", {})
    assert forced_review(tmp_path, ["I10"]) is None
    c.demote("E11", "y", {})
    assert "paused auto-coding here" in forced_review(tmp_path, ["I10"])


def test_unreadable_controls_fail_closed(tmp_path):
    (tmp_path / "assurance").mkdir()
    (tmp_path / "assurance" / "controls.json").write_text("{not json")
    assert "unreadable" in forced_review(tmp_path, ["I10"])


def test_unresolved_llm_objection_and_em_mismatch_are_found():
    view = {"text": NOTE, "result": {"codes": GOOD, "llm": {"verification": {"standing": ["unsupported I10"]}}},
            "claim": {"icd10": [{"code": "I10"}], "em": {"code": "99215"}}}
    rules = {f["rule"]: f["severity"] for f in reverify(view, "2026-12-01", "US")}
    assert rules["llm_objection_unresolved"] == "hard"
    assert rules.get("em_mismatch") in (None, "soft")


def test_weekly_report_counts_rules_and_actions(tmp_path):
    run_once(FakeWS(tmp_path, {"e1": (NOTE, GOOD), "e2": (NOTE, NEGATED)}), "US")
    r = report(tmp_path)
    assert r["reverified"] == 2 and r["with_hard_findings"] == 1 and r["hard_rate"] == 0.5
    assert r["findings_by_rule"]["negated"] == 1 and r["hard_by_family"] == {"R07": 1}
    assert [a["kind"] for a in r["actions"]] == ["demoted"] and r["chain"]["ok"]
    assert "needs" in r["code_mix_drift"]["note"]


def test_router_holds_a_demoted_family_in_a_real_flow(pipe, tmp_path, monkeypatch):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    real_route = type(p).route

    def always_auto(self, *a, **k):
        return {**real_route(self, *a, **{**k, "require_llm": False}), "decision": "auto"}
    monkeypatch.setattr(type(p), "route", always_auto)
    f = ws.get_flow("autonomous-coding")  # the same flow without the LLM step, which is not configured in tests
    f = {**f, "id": "no-llm", "nodes": [n for n in f["nodes"] if n["id"] != "llm"],
         "edges": [e for e in f["edges"] if "llm" not in (e["source"], e["target"])]
         + [{"id": "router-auto-claim", "source": "router", "sourceHandle": "auto", "target": "claim"}]}
    ws.save_flow(f)
    text = encs[0].text
    first = ws.submit(text, "no-llm")
    assert first["status"] == "finalized"
    codes = [c["code"] for c in ws.view(first["encounter_id"])["claim"]["icd10"]]
    Controls(tmp_path).demote(codes[0].split(".")[0][:3], "seeded fault", {})
    second = ws.submit(text, "no-llm")
    v = ws.view(second["encounter_id"])
    assert v["status"] == "pending_review"
    assert any("Intelligence Assurance paused" in r for r in v["result"]["reasons"])
    out = run_once(ws, "US")  # the auto-coded one is re-verified; the held one is not auto-coded
    assert out["reverified"] == 1


def test_api_restore_needs_admin_a_reason_and_is_logged(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(api, "ws", lambda: FakeWS(tmp_path, {"e2": (NOTE, NEGATED)}))
    c = TestClient(api.app)
    assert c.post("/assurance/run").json()["demoted"] == ["R07"]
    assert c.get("/assurance").json()["controls"]["families"]["R07"]
    assert c.post("/assurance/restore", json={"family": "R07", "reason": ""}).status_code == 422
    assert c.post("/assurance/restore", json={"family": "E11", "reason": "fixed"}).status_code == 409
    r = c.post("/assurance/restore", json={"family": "R07", "reason": "rule fixed and re-audited"},
               headers={"x-user-email": "lead@x"})
    assert r.status_code == 200 and "R07" not in r.json()["families"]
    last = AssuranceStore(tmp_path).entries("restored")[-1]
    assert last["by"] == "lead@x" and last["family"] == "R07"
    lines = AssuranceStore(tmp_path).path.read_text().splitlines()
    lines[0] = json.dumps({**json.loads(lines[0]), "hard": 0})
    AssuranceStore(tmp_path).path.write_text("\n".join(lines) + "\n")
    assert c.get("/assurance").status_code == 409


@pytest.mark.parametrize("span,status", [("Denies chest pain", "negated"), ("History of DVT", "historical"),
                                         ("Possible pneumonia", "uncertain"), ("Chest pain without radiation", "affirmed"),
                                         ("essential hypertension", "affirmed")])
def test_a_cue_at_the_start_of_the_cited_span_counts(span, status):
    """Found while building assurance: a span that itself began with 'Denies' read as affirmed."""
    from codingict.safety import span_context
    n = "ASSESSMENT: essential hypertension, stable. Denies chest pain. Chest pain without radiation. History of DVT. " \
        "Possible pneumonia."
    s = n.index(span)
    assert span_context(n, s, s + len(span))["status"] == status
