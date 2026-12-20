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
    import shutil

    from codingict import llm as llm_mod
    from codingict.graph import Workspace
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
    claims = {c["key"]: c for c in m["claims"]}
    assert claims["us-paid"]["state"] == "paid" and claims["us-denied"]["state"] == "denied", claims
    assert claims["india-cashless"]["state"] == "payment_instructed", claims
    first = {c["encounter_id"] for c in m["cases"]}
    m2 = demo.seed(ws)                                 # reset makes fresh encounters and keeps the old ones
    assert not first & {c["encounter_id"] for c in m2["cases"]}
    assert all(ws.view(e) is not None for e in first)


def test_showcase_uses_a_current_flow_when_the_stored_one_predates_the_llm_gate(tmp_path, monkeypatch):
    import shutil

    from codingict import llm as llm_mod
    from codingict.graph import Workspace
    monkeypatch.setattr(llm_mod, "review_codes", lambda *a, **k: {
        "agree": True, "missing_codes": [], "unsupported_codes": [], "em_agree": True, "suggested_em": None,
        "confidence": 1.0, "rationale": "agrees", "provider": "test", "model": "test"})
    shutil.copytree(ROOT / "artifacts/models/synthetic-v1", tmp_path / "models/synthetic-v1")
    ws = Workspace(tmp_path, default_model="synthetic-v1")
    old = ws.get_flow("autonomous-coding")
    old["nodes"] = [n for n in old["nodes"] if n["type"] != "llm.review"]
    old["edges"] = [e for e in old["edges"] if "llm" not in (e["source"], e["target"])] + \
        [{"id": "router-auto-claim", "source": "router", "sourceHandle": "auto", "target": "claim"}]
    ws.save_flow(old)
    assert demo.showcase_flow(ws) == demo.SHOWCASE_FLOW
    assert not any(n["type"] == "llm.review" for n in ws.get_flow("autonomous-coding")["nodes"])   # user's flow untouched
    m = demo.seed(ws)
    assert m["all_as_expected"], {c["key"]: c["got"] for c in m["cases"]}


def test_reset_reuses_untouched_claims(tmp_path, monkeypatch):
    from codingict import demo
    ws = type("W", (), {"root": tmp_path})()
    first = [{"key": k, "ok": True, "claim_id": "x" + k, "state": "s"} for k in ("us-paid", "us-denied", "india-cashless")]

    class Fake:
        def __init__(self, *a): pass
        def get(self, cid): return {"state": "s"}
    import codingict.rcm.claims as rc
    import codingict.tpa as tp
    monkeypatch.setattr(rc, "UsClaims", Fake); monkeypatch.setattr(tp, "Claims", Fake)
    assert demo.seed_claims(ws, [], {}, first) == first


def test_the_showcase_shows_only_the_claims_of_the_chosen_market(tmp_path, monkeypatch):
    """A workspace set to India has US claims switched off, so the showcase must not make or show them (and the reverse)."""
    import shutil

    from codingict import llm as llm_mod
    from codingict import market
    from codingict.graph import Workspace
    monkeypatch.setattr(llm_mod, "review_codes", lambda *a, **k: {
        "agree": True, "missing_codes": [], "unsupported_codes": [], "em_agree": True, "suggested_em": None,
        "confidence": 1.0, "rationale": "agrees", "provider": "test", "model": "test"})
    shutil.copytree(ROOT / "artifacts/models/synthetic-v1", tmp_path / "models/synthetic-v1")
    ws = Workspace(tmp_path, default_model="synthetic-v1")
    both = demo.seed(ws)                               # no market chosen: all three
    assert [c["key"] for c in both["claims"]] == ["us-paid", "us-denied", "india-cashless"]

    market.set_market(tmp_path, "IN", "admin@x.test")
    assert [c["key"] for c in demo.load(ws)["claims"]] == ["india-cashless"]       # what was made earlier is hidden
    india = demo.seed(ws)
    assert [c["key"] for c in india["claims"]] == ["india-cashless"] and india["claims"][0]["link"] == "/tpa"
    assert india["claims"][0]["claim_id"] == both["claims"][2]["claim_id"]         # untouched, so shown again
    from codingict.rcm.claims import UsClaims
    assert len(UsClaims(tmp_path / "us_claims.sqlite").list()) == 2                # and no new US claim was made

    market.set_market(tmp_path, "US", "admin@x.test")
    us = demo.seed(ws)
    assert [c["key"] for c in us["claims"]] == ["us-paid", "us-denied"]
    assert [c["key"] for c in demo.load(ws)["claims"]] == ["us-paid", "us-denied"]
    # Case 5 in a US-only workspace: the note becomes a claim, with no India bill estimate in the story.
    e2e_us = next(c for c in us["cases"] if c["expect"] == "e2e")
    assert e2e_us["payable"] is None and "end to end" in e2e_us["title"] and "India desk" in e2e_us["story"]
    e2e_in = next(c for c in india["cases"] if c["expect"] == "e2e")
    assert e2e_in["payable"] is not None and e2e_in["title"] == "Note and bill to claim and estimate"


def test_a_case_stopped_by_an_unsettled_objection_is_explained(tmp_path):
    from codingict import demo

    class WS:
        def view(self, eid):
            return {"status": "pending_review", "result": {"reasons": ["LLM (x): ..."], "llm": {"verification": {
                "objections": [{"code": "Z79.4", "outcome": "rejected", "rule": "V3"},
                               {"code": "I50.42", "outcome": "unresolved", "rule": None}],
                "standing": ["unsupported I50.42"]}}}}
    w = demo.why_a_coder(WS(), "e1")
    assert w["kind"] == "llm_objection" and "unsupported I50.42" in w["text"] and "Z79.4 (V3)" in w["text"]


def test_showcase_claims_belong_to_cases(tmp_path, monkeypatch):
    """US claims join the case of the encounter they were billed from; the India claim gets an India case."""
    from codingict import api, market
    from codingict.case_registry import CaseRegistry
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    api.ws.cache_clear()
    import shutil
    from pathlib import Path
    shutil.copytree(Path(__file__).resolve().parents[2] / "artifacts" / "models", tmp_path / "models")
    market.set_market(tmp_path, "US", "admin@x")
    from codingict import demo
    out = demo.seed(api.ws())
    reg = CaseRegistry(tmp_path / "case_registry.sqlite", api.ws().tenant)
    claims = {c["key"]: c for c in out["claims"] if c.get("claim_id")}
    assert set(claims) == {"us-paid", "us-denied"}, out["claims"]          # a US workspace has no India claim
    for key in ("us-paid", "us-denied"):
        enc_case = reg.case_of("encounter", reg.get(claims[key]["case_id"])["links"][0]["source_id"])
        assert claims[key]["case_id"] == enc_case and reg.get(enc_case)["market"] == "US"
    market.set_market(tmp_path, "IN", "admin@x")
    india = {c["key"]: c for c in demo.seed(api.ws())["claims"] if c.get("claim_id")}
    assert set(india) == {"india-cashless"} and reg.get(india["india-cashless"]["case_id"])["market"] == "IN"
    api.ws.cache_clear()
