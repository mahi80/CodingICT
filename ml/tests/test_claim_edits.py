"""Pre-bill claim edits, effective dating, replay, and shadow-mode autonomy."""

import json

import pytest

from codingict.edits import PACKS, evaluate
from codingict.flow import PALETTE
from test_pipeline import _workspace, pipe  # noqa: F401  (fixture reuse)


def _ids(r):
    return {f["edit"] for f in r["findings"]}


def test_structural_edits_deny_unbillable_claims():
    r = evaluate(["E10.9", "E11.9"], "99213", "Established patient office visit. 40-year-old male", dos="2026-12-01")
    assert "C04" in _ids(r) and not r["clean"]
    assert "C03" in _ids(evaluate(["Z68.34"], None, dos="2026-12-01"))  # BMI code can't stand alone
    assert "C01" in _ids(evaluate([], "99213", dos="2026-12-01"))
    assert "C10" in _ids(evaluate(["I10"], "99204", "Established patient office visit", dos="2026-12-01"))
    assert "C08" in _ids(evaluate(["Z00.00"], None, "12-year-old female", dos="2026-12-01"))
    ok = evaluate(["E11.9", "I10"], "99213", "Established patient office visit. 60-year-old female", dos="2026-12-01")
    assert ok["clean"] and not ok["findings"]


def test_review_edits_do_not_deny():
    r = evaluate(["J06.9", "R05.9"], "99213", dos="2026-12-01")
    assert _ids(r) == {"C05"} and r["clean"]  # likely denial, but a person decides


def test_payer_policy_only_applies_inside_its_effective_window():
    codes = ["E11.9", "Z68.34"]  # BMI code without a weight diagnosis: Demo Payer A denies from 2027-01-01
    before = evaluate(codes, "99213", payer="demo-payer-a", dos="2026-12-15")
    after = evaluate(codes, "99213", payer="demo-payer-a", dos="2027-01-15")
    assert "A01" not in _ids(before) and "A01" in before["not_in_force"]
    assert "A01" in _ids(after) and not after["clean"]
    assert "A01" not in _ids(evaluate(codes, "99213", payer="demo-payer-b", dos="2027-01-15"))


def test_code_set_release_must_be_in_effect_on_date_of_service():
    r = evaluate(["I10"], "99213", dos="2026-06-01")
    assert any("before the loaded release" in f["message"] for f in r["findings"])


def test_edits_are_deterministic_and_versioned():
    a = evaluate(["E10.9", "E11.9"], "99215", payer="demo-payer-b", dos="2027-02-01")
    b = evaluate(["E10.9", "E11.9"], "99215", payer="demo-payer-b", dos="2027-02-01")
    assert a == b
    assert [p["version"] for p in a["packs"]] == [PACKS["core"].version, PACKS["demo-payer-b"].version]
    with pytest.raises(ValueError):
        evaluate(["I10"], None, payer="no-such-payer")


def test_prebill_node_routes_exceptions_and_records_pack_versions():
    fn = PALETTE["edits.prebill"].run
    s = {"text": "Established patient office visit", "rules": {"codes": ["E10.9", "E11.9"]}, "em": "99213",
         "payer": "none", "date_of_service": "2026-12-01",
         "result": {"decision": "auto", "reasons": [], "provenance": {"model_version": "m"}}}
    out = fn(s, {}, None)
    assert out["_port"] == "exception" and out["result"]["decision"] == "review"
    assert out["result"]["provenance"]["edit_packs"]["core"] == PACKS["core"].version
    s["rules"]["codes"] = ["J06.9", "R05.9"]  # review-severity only
    assert fn(s, {"block_on": "deny"}, None)["_port"] == "pass"
    assert fn(s, {"block_on": "deny+review"}, None)["_port"] == "exception"


def test_shadow_mode_reviews_everything_and_measures_agreement(pipe, tmp_path, monkeypatch):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    flow = ws.get_flow("pilot-shadow")
    for n in flow["nodes"]:
        if n["type"] == "route.automl":
            n["config"]["threshold"] = 0.0  # the router would auto-code everything
    ws.save_flow(flow)
    out = ws.submit(encs[0].text, "pilot-shadow", payer="demo-payer-b", date_of_service="2027-03-01")
    assert out["status"] == "pending_review"
    assert any("Shadow mode" in r for r in out["result"]["reasons"])
    assert out["result"]["edits"]["payer"] == "demo-payer-b"
    done = ws.review(out["encounter_id"], "approve", reviewer="coder@example.com")
    assert done["claim"]["edits"]["date_of_service"] == "2027-03-01"
    rec = json.loads(ws.feedback_path.read_text().splitlines()[-1])
    assert rec["autonomy"] == "shadow" and rec["would_auto"] is True

    replay = ws.replay_edits(out["encounter_id"])
    assert replay["same_packs"] and replay["added"] == [] and replay["removed"] == []
    later = ws.replay_edits(out["encounter_id"], date_of_service="2027-12-01")  # Payer B rule has expired
    assert "B01" in later["replayed"]["not_in_force"]

    from codingict import api
    monkeypatch.setattr(api, "ws", lambda: ws)
    sh = api.shadow_agreement()
    assert sh["would_auto"] == 1 and sh["agreed"] == 1 and 0 < sh["agreement_lower_95"] < 1


def test_unknown_payer_is_rejected(pipe, tmp_path):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    with pytest.raises(ValueError):
        ws.submit(encs[0].text, "autonomous-coding", payer="mystery")
