"""M15 customer configuration: provider and payer masters and coding conventions as versioned, approved records;
conventions hold claims on every flow shape; encounters and claims keep the record versions they were decided under,
so a replay gives the same answer after the configuration has changed."""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from codingict import api, market, rcm_api
from codingict import customer_config as cc
from codingict.customer_config.registry import FILE
from codingict.policies.registry import (
    RegistryError,
    RuleApprovalError,
    RuleImmutableError,
)
from codingict.rcm.claims import UsClaims
from codingict.rcm.x12 import npi_valid
from codingict.rcm_api import SYNTHETIC

MODELS = Path(__file__).resolve().parents[2] / "artifacts" / "models"
S = Path(__file__).parent / "interop_samples"


def _rec(kind: str, content: dict, **kw) -> dict:
    return {"kind": kind, "market": "US", "source": "customer list (synthetic)", "effective_from": "2026-01-01",
            "content": content, **kw}


def _publish(reg, record: dict, author="author@x", reviewer="reviewer@x", approver="approver@x") -> dict:
    d = reg.create_draft(record, author)
    reg.submit_review(d["record_id"], reviewer)
    reg.approve(d["record_id"], approver)
    return reg.publish(d["record_id"])


def _revise(reg, ref: str, changes: dict) -> dict:
    d = reg.revise(ref, changes, author="author@x")
    reg.submit_review(d["record_id"], "reviewer@x")
    reg.approve(d["record_id"], "approver@x")
    return reg.publish(d["record_id"])


def _conv(prefixes: list[str], **kw) -> dict:
    return _rec("convention", {"type": "never_auto_code", "code_prefixes": prefixes,
                               "reason": "Always reviewed by a coder here", **kw})


@pytest.fixture
def root(tmp_path):
    market.set_market(tmp_path, "US", "admin@x")
    return tmp_path


# ------------------------------------------------------------------------------------------------ records

def test_a_record_needs_a_second_person_and_cannot_change_once_published(root):
    reg = cc.registry(root)
    d = reg.create_draft(_conv(["F"]), "author@x")
    assert d["status"] == "draft" and d["licence"] == "customer-supplied" and d["title"].startswith("Always reviewed")
    assert cc.snapshot(root, "2026-06-01") is None                     # a draft is not in force
    with pytest.raises(RuleApprovalError):
        reg.submit_review(d["record_id"], "Author@x")                  # the author, however it is typed
    reg.submit_review(d["record_id"], "reviewer@x")
    with pytest.raises(RuleApprovalError):
        reg.approve(d["record_id"], "author@x")
    reg.approve(d["record_id"], "approver@x")
    assert cc.snapshot(root, "2026-06-01") is None                     # approved is still not in force
    v1 = reg.publish(d["record_id"])
    assert v1["status"] == "published" and cc.snapshot(root, "2026-06-01")["records"] == [v1["record_id"]]
    with pytest.raises(RuleImmutableError):
        reg.update_draft(v1["record_id"], content={"type": "never_auto_code", "code_prefixes": ["Z"], "reason": "x y z"})

    with pytest.raises(RegistryError, match="effective_from after 2026-01-01"):
        reg.revise(v1["record_id"], {"content": _conv(["E"])["content"]}, author="author@x")
    v2 = _revise(reg, v1["record_id"], {"effective_from": "2026-09-01", "content": _conv(["E"])["content"]})
    assert v2["version"] == "2" and reg.get(v1["record_id"])["status"] == "superseded"
    assert reg.get(v1["record_id"])["effective_to"] == "2026-08-31"
    assert [r["record_id"] for r in cc.effective(root, "2026-06-01")] == [v1["record_id"]]
    assert [r["record_id"] for r in cc.effective(root, "2026-10-01")] == [v2["record_id"]]
    changes = cc.diff(reg.get(v1["record_id"]), v2)
    assert {"field": "content.code_prefixes", "from": ["F"], "to": ["E"]} in changes


@pytest.mark.parametrize("record, message", [
    (_rec("provider", {"name": "X Clinic", "npi": "1234567890"}), "valid check digit"),
    (_rec("provider", {"name": "X Clinic", "npi": "1234567893", "taxonomy": "207Q"}), "taxonomy"),
    (_rec("provider", {"name": "X Clinic", "npi": "1234567893", "tax_id": "12-345"}), "tax_id must be 9 digits"),
    (_rec("provider", {"name": "X Clinic", "npi": "1234567893", "ssn": "000"}), "unknown field"),
    (_rec("provider", {"name": "X Clinic", "npi": "1234567893", "address": {"line": "1 Main", "city": "A", "state": "Texas", "zip": "1"}}), "two-letter state"),
    (_rec("payer", {"name": "Plan", "payer_ids": ["a b"]}), "payer_ids"),
    (_rec("payer", {"name": "Plan", "edit_pack": "not-a-pack"}), "edit_pack must be one of"),
    (_rec("payer", {"name": "Plan", "timely_filing_days": 5}), "30 to 1095"),
    (_rec("payer", {"name": "Plan", "payer_ids": ["SBX01"]}, market="IN"), "unknown field"),
    (_rec("convention", {"type": "always_code_laterality", "reason": "from the imaging report"}), "something the product can enforce"),
    (_rec("convention", {"type": "never_auto_code", "code_prefixes": ["10F"], "reason": "bad prefix"}), "start of an ICD-10 code"),
    (_rec("convention", {"type": "never_auto_code", "code_prefixes": ["F"]}), "reason is required"),
    (_rec("convention", {"type": "review_when_note_mentions", "phrases": ["ab"], "reason": "too short"}), "phrases"),
    (_rec("convention", {"type": "never_auto_code", "code_prefixes": ["F"], "reason": "ok ok", "queue": "Bad Queue"}), "queue"),
    (_rec("contract", {"name": "x"}), "kind must be one of"),
    ({**_rec("payer", {"name": "Plan"}), "market": "GB"}, "market must be one of"),
    ({**_rec("payer", {"name": "Plan"}), "source": ""}, "source is required"),
])
def test_a_record_the_product_cannot_act_on_is_refused(root, record, message):
    with pytest.raises((RegistryError, ValueError), match=message):
        cc.registry(root).create_draft(record, "author@x")
    assert cc.registry(root).all() == []


def test_two_open_records_cannot_claim_the_same_npi_payer_id_or_name(root):
    reg = cc.registry(root)
    p = reg.create_draft(_rec("provider", {"name": "Synthetic Clinic", "npi": "1234567893"}), "a@x")
    assert p["id"] == "npi-1234567893"
    with pytest.raises(RegistryError, match="already in the provider master"):
        reg.create_draft(_rec("provider", {"name": "Other name", "npi": "1234567893"}, id="second-copy"), "a@x")
    reg.create_draft(_rec("payer", {"name": "Synthetic Health Plan", "aliases": ["SHP"], "payer_ids": ["sbx01"]}), "a@x")
    with pytest.raises(RegistryError, match="payer id SBX01 already belongs"):
        reg.create_draft(_rec("payer", {"name": "Another Plan", "payer_ids": ["SBX01"]}), "a@x")
    with pytest.raises(RegistryError, match="already belongs"):
        reg.create_draft(_rec("payer", {"name": "Third Plan", "aliases": ["  synthetic   HEALTH plan "]}), "a@x")


def test_snapshot_and_replay_use_the_exact_record_versions(root):
    reg = cc.registry(root)
    v1 = _publish(reg, _conv(["I"]))
    before = cc.snapshot(root, "2026-06-01")
    held = cc.replay(root, before, ["I10", "E11.9"], "")
    assert [h["record"] for h in held["holds"]] == [v1["record_id"]] and held["holds"][0]["matched"] == ["I10"]

    v2 = _revise(reg, v1["record_id"], {"effective_from": "2026-09-01", "content": _conv(["E"])["content"]})
    assert cc.snapshot(root, "2026-06-01") == before                    # the past did not change
    assert cc.replay(root, before, ["I10", "E11.9"], "") == held        # the old decision replays identically
    later = cc.snapshot(root, "2026-10-01")
    assert later["records"] == [v2["record_id"]] and later["fingerprint"] != before["fingerprint"]
    assert [h["matched"] for h in cc.replay(root, later, ["I10", "E11.9"], "")["holds"]] == [["E11.9"]]

    reg.retire(v2["record_id"], "admin@x", "no longer needed", effective_to="2026-11-30")
    assert cc.snapshot(root, "2026-12-15") is None and cc.snapshot(root, "2026-10-01") == later


def test_a_published_record_edited_behind_the_lifecycle_holds_the_claim(root):
    v1 = _publish(cc.registry(root), _conv(["I"]))
    snap = cc.snapshot(root, "2026-06-01")
    path = root / FILE
    data = json.loads(path.read_text())
    data["records"][0]["content"]["code_prefixes"] = ["Z"]              # someone edits the file by hand
    path.write_text(json.dumps(data))
    with pytest.raises(RegistryError, match="differ from the snapshot"):
        cc.load(root, snap["records"], snap["fingerprint"])
    holds = cc.holds(root, snap, ["E11.9"], "")
    assert len(holds) == 1 and "could not be read" in holds[0]["reason"] and v1["record_id"] in snap["records"]


def test_a_workspace_only_uses_its_own_market(tmp_path):
    market.set_market(tmp_path, "IN", "admin@x")
    reg = cc.registry(tmp_path)
    _publish(reg, _conv(["F"]))                                         # a US record in an India workspace
    assert cc.snapshot(tmp_path, "2026-06-01") is None
    _publish(reg, {**_rec("payer", {"name": "Bharat Health Insurance"}), "market": "IN"})
    assert [r["market"] for r in cc.effective(tmp_path, "2026-06-01")] == ["IN"]
    market.set_market(tmp_path, "ALL", "admin@x")                       # no market chosen: both apply
    assert sorted(r["market"] for r in cc.effective(tmp_path, "2026-06-01")) == ["IN", "US"]


# ------------------------------------------------------------------------------------------------ coding flow

@pytest.fixture(scope="module")
def coded(tmp_path_factory):
    """A workspace with the shipped model, and a synthetic note the router-less flow finalizes on its own."""
    from codingict.graph import Workspace
    from codingict.synth import generate
    root = tmp_path_factory.mktemp("cc")
    shutil.copytree(MODELS, root / "models")
    market.set_market(root, "US", "admin@x")
    ws = Workspace(root)
    for enc in generate(40, seed=5):
        out = ws.submit(enc.text, "behavioral-health-review", date_of_service="2026-06-01")
        if out["status"] == "finalized" and (out["claim"] or {}).get("source") == "autonomous":
            return ws, enc.text, [c["code"] for c in out["claim"]["icd10"]], out
    pytest.skip("no synthetic note finalized on its own in the behavioural-health flow")


def test_a_convention_holds_a_claim_on_a_flow_without_a_router_and_replays(coded, monkeypatch):
    ws, text, codes, free = coded
    assert free["customer_config"] is None and [t["node"] for t in free["trace"]][-1] == "claim"
    reg = cc.registry(ws.root)
    v1 = _publish(reg, _conv([codes[0][:3]], queue="specialist"))

    held = ws.submit(text, "behavioral-health-review", date_of_service="2026-06-01")
    assert held["status"] == "pending_review" and held["pending"]["queue"] == "specialist"
    assert held["waiting_on"] == ["claim"]                               # shown on the 'Finalize claim' step
    assert any(v1["record_id"] in r and codes[0] in r for r in held["pending"]["reasons"])
    assert held["customer_config"]["records"] == [v1["record_id"]]
    received = next(e for e in ws.audit(held["encounter_id"]) if e["event_type"] == "EncounterReceived")
    assert received["payload"]["customer_config"] == held["customer_config"]

    done = ws.review(held["encounter_id"], "approve", reviewer="coder@x")
    assert done["status"] == "finalized" and done["claim"]["source"] == "coder"

    # A later version stops holding these codes. New encounters follow it; the old one replays as it was decided.
    v2 = _revise(reg, v1["record_id"], {"effective_from": "2026-09-01", "content": _conv(["Q99"])["content"]})
    after = ws.submit(text, "behavioral-health-review", date_of_service="2026-10-01")
    assert after["status"] == "finalized" and after["customer_config"]["records"] == [v2["record_id"]]
    monkeypatch.setattr(api, "ws", lambda: ws)
    r = TestClient(api.app).get(f"/customer-config/replay/{held['encounter_id']}").json()
    assert r["recorded"]["records"] == [v1["record_id"]] and r["date_of_service"] == "2026-06-01"
    assert [h["record"] for h in r["then"]["holds"]] == [v1["record_id"]]
    assert r["today"]["snapshot"]["records"] == [v1["record_id"]] and r["same"] is True   # same date, same records
    assert "text" not in json.dumps(r) and text[:40] not in json.dumps(r)
    reg.retire(v2["record_id"], "admin@x", "test over", effective_to="2026-10-02")


def test_a_convention_names_the_review_queue_whatever_sent_the_claim_to_review(coded):
    ws, text, codes, _ = coded
    rec = _publish(cc.registry(ws.root), _conv([codes[0][:3]], queue="specialist") | {"effective_from": "2029-01-01"})
    # The standard flow has its own review step with the 'general' queue; the convention's queue still applies.
    out = ws.submit(text, "autonomous-coding", date_of_service="2029-02-01")
    assert out["status"] == "pending_review" and out["pending"]["queue"] == "specialist"
    assert any(rec["record_id"] in r for r in out["pending"]["reasons"])
    assert sum(rec["record_id"] in r for r in out["pending"]["reasons"]) == 1        # said once
    before = ws.submit(text, "autonomous-coding", date_of_service="2028-12-01")       # before the convention starts
    assert before["status"] != "pending_review" or before["pending"]["queue"] == "general"
    cc.registry(ws.root).retire(rec["record_id"], "admin@x", "test over", effective_to="2029-02-02")


def test_a_phrase_convention_holds_only_notes_that_mention_it(coded):
    ws, text, _codes, _ = coded
    rec = _publish(cc.registry(ws.root), _rec("convention", {
        "type": "review_when_note_mentions", "phrases": ["workers' compensation", "motor vehicle"],
        "reason": "Third-party liability claims are coded by the liability team"}, effective_from="2027-01-01"))
    plain = ws.submit(text, "behavioral-health-review", date_of_service="2027-02-01")
    assert plain["status"] == "finalized"
    flagged = ws.submit(text + "\nSeen under Workers' Compensation after a fall at work.", "behavioral-health-review",
                        date_of_service="2027-02-01")
    assert flagged["status"] == "pending_review" and flagged["pending"]["queue"] == "holds"
    assert any(rec["record_id"] in r and "workers' compensation" in r for r in flagged["pending"]["reasons"])
    cc.registry(ws.root).retire(rec["record_id"], "admin@x", "test over", effective_to="2027-02-02")


def test_a_note_with_no_codes_is_never_finalized_on_its_own(coded):
    from types import SimpleNamespace

    from codingict import flow
    assert [h["source"] for h in flow._holds({"rules": {"codes": []}, "text": "x"}, SimpleNamespace(feedback_path=None))] == ["no_codes"]
    assert flow._holds({"rules": {"codes": ["I10"]}, "text": "x"}, SimpleNamespace(feedback_path=None)) == []

    ws, _text, _codes, _ = coded
    # Found on the live demo on 18 Dec 2026: the router-less flow finalized this note with no diagnosis at all.
    note = ("VISIT TYPE: Established patient office visit\nSPECIALTY: Pulmonology\n"
            "CHIEF COMPLAINT: Cough for two weeks (synthetic test note).\nASSESSMENT AND PLAN:\n"
            "1. Acute bronchitis - improving. Continue supportive care and fluids.\n"
            "2. Follow up in two weeks if the cough persists.")
    out = ws.submit(note, "behavioral-health-review", date_of_service="2025-03-01")
    if (out.get("result") or {}).get("codes"):
        pytest.skip("this model proposes codes for the note, so it is not an empty claim")
    assert out["status"] == "pending_review" and out["pending"]["queue"] == "holds"
    assert any("No diagnosis code" in r for r in out["pending"]["reasons"]) and out["claim"] is None
    done = ws.review(out["encounter_id"], "edit", codes=["J20.9"], reason="model_error", reviewer="coder@x")
    assert done["status"] == "finalized" and done["claim"]["source"] == "coder"
    assert [c["code"] for c in done["claim"]["icd10"]] == ["J20.9"]


def test_an_assurance_pause_holds_a_flow_without_a_router(coded):
    from codingict.assurance.controls import Controls
    from codingict.router import code_family
    ws, text, codes, _ = coded
    controls = Controls(ws.root)
    controls.demote(code_family(codes[0]), "seeded fault", {})
    try:
        out = ws.submit(text, "behavioral-health-review", date_of_service="2025-03-01")
        assert out["status"] == "pending_review" and out["pending"]["queue"] == "holds"
        assert any("Intelligence Assurance paused" in r for r in out["pending"]["reasons"])
    finally:
        controls.restore(code_family(codes[0]))
    assert ws.submit(text, "behavioral-health-review", date_of_service="2025-03-01")["status"] == "finalized"


def test_assurance_flags_an_auto_coded_claim_a_convention_said_to_hold(coded):
    from codingict.assurance.checks import reverify
    ws, _text, codes, free = coded
    rec = _publish(cc.registry(ws.root), _conv([codes[0][:3]]) | {"effective_from": "2028-01-01"})
    snap = cc.snapshot(ws.root, "2028-02-01")
    seeded = {**free, "customer_config": snap}                          # as if the gate had been bypassed
    findings = reverify(seeded, "2028-02-01", "US", ws.root)
    hit = [f for f in findings if f["rule"] == "convention_bypassed"]
    assert len(hit) == 1 and hit[0]["severity"] == "hard" and hit[0]["code"] == codes[0]
    assert not [f for f in reverify(free, "2028-02-01", "US", ws.root) if f["rule"] == "convention_bypassed"]
    cc.registry(ws.root).retire(rec["record_id"], "admin@x", "test over", effective_to="2028-02-02")


def test_a_payer_name_from_an_ehr_document_maps_through_the_payer_master(coded, monkeypatch):
    ws, _text, _codes, _ = coded
    rec = _publish(cc.registry(ws.root), _rec("payer", {
        "name": "Synthetic Health", "aliases": ["Synthetic Health Plan"], "edit_pack": "medicare"},
        effective_from="2027-01-01"))
    monkeypatch.setattr(api, "ws", lambda: ws)
    j = TestClient(api.app).post("/interop/code", content=(S / "ccda_structured.xml").read_bytes()).json()
    assert j["status"] == "coded" and j["payer"] == "medicare" and j["payer_record"] == rec["record_id"]
    assert j["notes"] == [] and rec["record_id"] in j["encounter"]["customer_config"]["records"]
    assert cc.replay(ws.root, j["encounter"]["customer_config"], [], "", "synthetic health plan")["edit_pack"] == "medicare"
    cc.registry(ws.root).retire(rec["record_id"], "admin@x", "test over", effective_to="2027-01-31")


# ------------------------------------------------------------------------------------------------ US claims

def _claim(**kw) -> dict:
    d = json.loads(json.dumps(SYNTHETIC))
    d.update(service_date="2026-12-01", diagnoses=["J06.9"], lines=[{"code": "99213", "charge": 95.0, "pointers": [1]}])
    d.update(kw)
    return d


def _other_npi() -> str:
    return next(str(n) for n in range(1000000000, 1000001000) if npi_valid(str(n)) and str(n) != SYNTHETIC["billing_provider"]["npi"])


def test_a_claim_is_checked_against_the_masters_and_keeps_the_versions_used(root):
    s = UsClaims(root / "us_claims.sqlite")
    free = s.create("biller@x", _claim())
    assert free["state"] == "ready" and free["filing_limit_days"] == 365 and free["filing_limit_source"] == "default"
    assert "customer_config" not in free                               # nothing set up: nothing changes

    reg = cc.registry(root)
    bp, payer = SYNTHETIC["billing_provider"], SYNTHETIC["payer"]
    prov = _publish(reg, _rec("provider", {"name": bp["name"], "npi": bp["npi"], "role": "billing"}))
    pay = _publish(reg, _rec("payer", {"name": payer["name"], "payer_ids": [payer["payer_id"]], "timely_filing_days": 180}))

    c = s.create("biller@x", _claim())
    assert c["state"] == "ready" and c["filing_limit_days"] == 180 and c["filing_limit_source"] == pay["record_id"]
    assert c["customer_config"]["records"] == [prov["record_id"], pay["record_id"]]
    assert c["customer_config"]["payer"] == pay["record_id"] and c["customer_config"]["provider"] == prov["record_id"]
    assert c["timely_filing"]["deadline"] == "2027-05-30"

    unknown = s.create("biller@x", _claim(billing_provider={**bp, "npi": _other_npi()}))
    assert unknown["state"] == "incomplete" and any("not in the provider master" in i for i in unknown["issues"])
    fixed = s.update(unknown["id"], "biller@x", {"billing_provider": bp})
    assert fixed["state"] == "ready" and fixed["customer_config"]["provider"] == prov["record_id"]
    wrong_payer = s.create("biller@x", _claim(payer={"name": "Unknown Plan", "payer_id": "ZZZ99"}))
    assert wrong_payer["state"] == "incomplete" and any("not in the payer master" in i for i in wrong_payer["issues"])

    own = s.create("biller@x", _claim(filing_limit_days=90))
    assert own["filing_limit_days"] == 90 and own["filing_limit_source"] == "claim"   # what the biller typed wins
    early = s.create("biller@x", _claim(service_date="2025-06-01"))                   # before the masters took effect
    assert early["filing_limit_days"] == 365 and "customer_config" not in early and early["state"] == "ready"

    # The payer's limit changes later. The old claim keeps what it was decided under, and its records still load.
    v2 = _revise(reg, pay["record_id"], {"effective_from": "2027-06-01", "content": {**pay["content"], "timely_filing_days": 120}})
    again = s.get(c["id"])
    assert again["filing_limit_days"] == 180 and again["customer_config"]["payer"] == pay["record_id"]
    loaded = cc.load(root, again["customer_config"]["records"], again["customer_config"]["fingerprint"])
    assert [r["content"].get("timely_filing_days") for r in loaded] == [None, 180]
    new = s.create("biller@x", _claim(service_date="2027-07-01"))
    assert new["filing_limit_days"] == 120 and new["customer_config"]["payer"] == v2["record_id"]


def test_rendering_only_provider_and_enrolment_are_issues(root):
    s = UsClaims(root / "us_claims.sqlite")
    reg = cc.registry(root)
    bp, payer = SYNTHETIC["billing_provider"], SYNTHETIC["payer"]
    pay = _publish(reg, _rec("payer", {"name": payer["name"], "payer_ids": [payer["payer_id"]]}))
    prov = _publish(reg, _rec("provider", {"name": bp["name"], "npi": bp["npi"], "role": "rendering"}))
    c = s.create("biller@x", _claim())
    assert c["state"] == "incomplete" and any("rendering provider only" in i for i in c["issues"])
    _revise(reg, prov["record_id"], {"effective_from": "2026-06-01", "content": {
        "name": bp["name"], "npi": bp["npi"], "role": "both", "payer_enrolment": ["payer-us-some-other-plan"]}})
    c2 = s.create("biller@x", _claim())
    assert c2["state"] == "incomplete" and any(f"not enrolled with {pay['id']}" in i for i in c2["issues"])


def test_the_showcase_claims_are_not_checked_against_a_customers_masters(root):
    reg = cc.registry(root)
    _publish(reg, _rec("payer", {"name": "Only This Plan", "payer_ids": ["ONLY1"]}))
    s = UsClaims(root / "us_claims.sqlite")
    assert s.create("demo@x", _claim(), masters=False)["state"] == "ready"
    assert s.create("biller@x", _claim())["state"] == "incomplete"


# ------------------------------------------------------------------------------------------------ HTTP

TOKEN = {"x-backend-token": "t"}


def _as(email: str) -> dict:
    return {**TOKEN, "x-user-email": email}


@pytest.fixture
def signed_in(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "t")
    monkeypatch.setenv("ADMIN_EMAILS", "a1@x.example,a2@x.example,a3@x.example")
    monkeypatch.setenv("APPROVED_EMAILS", "coder@x.example")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    market.set_market(tmp_path, "US", "a1@x.example")
    monkeypatch.setattr(api, "ws", lambda *a, **k: SimpleNamespace(root=tmp_path, view=lambda e: None))
    rcm_api._store.cache_clear()
    c = TestClient(api.app)
    for email in ("a1@x.example", "a2@x.example", "a3@x.example", "coder@x.example"):
        assert c.post("/auth/users/login", headers=TOKEN, json={
            "email": email, "name": email, "provider": "google", "email_verified": True}).status_code == 200
    return c


def test_the_lifecycle_over_http_uses_the_signed_in_people(signed_in):
    c = signed_in
    a1, a2, a3, coder = (_as(e) for e in ("a1@x.example", "a2@x.example", "a3@x.example", "coder@x.example"))
    record = {"kind": "provider", "source": "provider roster (synthetic)", "effective_from": "2026-01-01",
              "content": {"name": "Synthetic Clinic", "npi": "1234567893", "tax_id": "123456789", "role": "both"}}
    assert c.post("/customer-config/drafts", json={"record": record}, headers=coder).status_code == 403
    assert c.get("/customer-config", headers=coder).status_code == 403          # drafts and the review trail
    assert c.post("/customer-config/drafts", json={"record": record}).status_code == 401
    assert c.post("/customer-config/drafts", json={"record": record, "acting_as": "a2@x.example"}, headers=a1).status_code == 422
    assert c.post("/customer-config/drafts", json={"record": {**record, "market": "IN"}}, headers=a1).status_code == 422

    d = c.post("/customer-config/drafts", json={"record": record}, headers=a1)
    assert d.status_code == 200, d.text
    ref = d.json()["record_id"]
    assert d.json()["author"] == "a1@x.example" and d.json()["market"] == "US" and ref == "npi-1234567893@1"
    assert c.post(f"/customer-config/{ref}/submit-review", headers=a1).status_code == 409    # own draft
    assert c.post(f"/customer-config/{ref}/submit-review", json={"acting_as": "a2@x.example"}, headers=a1).status_code == 422
    assert c.post(f"/customer-config/{ref}/submit-review", headers=a2).json()["reviewer"] == "a2@x.example"
    assert c.post(f"/customer-config/{ref}/approve", headers=a1).status_code == 409
    assert c.post(f"/customer-config/{ref}/approve", headers=a3).json()["approver"] == "a3@x.example"
    assert c.get("/customer-config/effective", headers=coder).json()["records"] == []       # approved, not published
    assert c.post(f"/customer-config/{ref}/publish", headers=a1).json()["status"] == "published"

    seen = c.get("/customer-config/effective?kind=provider", headers=coder).json()
    assert seen["snapshot"]["records"] == [ref] and seen["records"][0]["content"]["npi"] == "1234567893"
    assert "tax_id" not in seen["records"][0]["content"] and "author" not in seen["records"][0]
    over = c.get("/customer-config", headers=a1).json()
    assert over["in_force"]["counts"] == {"provider": 1, "payer": 0, "convention": 0} and over["markets"] == ["US"]
    exp = c.get("/customer-config/export", headers=a2).json()
    assert exp["fingerprint"] == seen["snapshot"]["fingerprint"]
    assert (exp["records"][0]["author"], exp["records"][0]["reviewer"], exp["records"][0]["approver"]) == (
        "a1@x.example", "a2@x.example", "a3@x.example")
    assert c.get("/customer-config/export", headers=coder).status_code == 403

    assert c.post(f"/customer-config/{ref}/revise", json={"content": {**record["content"], "specialty": "Family medicine"}},
                  headers=a2).status_code == 422                                 # no new effective date
    v2 = c.post(f"/customer-config/{ref}/revise", headers=a2, json={
        "effective_from": "2026-07-01", "content": {**record["content"], "specialty": "Family medicine"}})
    assert v2.status_code == 200 and v2.json()["record_id"] == "npi-1234567893@2" and v2.json()["author"] == "a2@x.example"
    diff = c.get(f"/customer-config/diff?a={ref}&b=npi-1234567893@2", headers=a1).json()
    assert {"field": "content.specialty", "from": None, "to": "Family medicine"} in diff["changes"]
    assert c.put(f"/customer-config/drafts/{ref}", json={"title": "x"}, headers=a1).status_code == 409   # published
    assert c.post(f"/customer-config/{ref}/retire", json={"reason": "left the practice"}, headers=a3).json()["status"] == "retired"
    assert c.get("/customer-config/records/nope@1", headers=a1).status_code == 404
    assert c.get("/customer-config/replay/enc-unknown", headers=coder).status_code == 404
