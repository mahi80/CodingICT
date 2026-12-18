"""Milestone 5: registry-backed payer policy engine, citations, conflicts, stages and HTTP admin API."""
from __future__ import annotations

import copy

import pytest
from fastapi.testclient import TestClient

from codingict.policies import (
    NoEffectiveRule,
    PayerPolicyEngine,
    RuleRegistry,
    estimate_bill,
    publish_schedule,
)


def _policy(**over):
    p = {
        "source": "Synthetic Policy Schedule",
        "version": "demo-1",
        "sum_insured": 300000.0,
        "used_sum_insured": 0.0,
        "copay_pct": 10.0,
        "room_rent_cap_per_day": 3500.0,
        "proportionate_deduction": True,
        "proportionate_categories": ["surgery", "consultation", "investigation"],
        "sub_limits": {"pharmacy": 8000.0},
        "non_payable": [{"match": "registration", "clause": "item 4 admin charges"}],
        "tax_payable": True,
    }
    p.update(over)
    return p


def _bill():
    return {
        "items": [
            {"description": "Room Rent (3 days)", "category": "room", "amount": 13500.0},
            {"description": "Consultation", "category": "consultation", "amount": 2500.0},
            {"description": "Pharmacy", "category": "pharmacy", "amount": 8750.0},
            {"description": "Registration charges", "category": "other", "amount": 500.0},
        ],
        "tax": 0.0,
    }


def _prov():
    return {
        "sum_insured": {"clause": "3.1", "page": 1},
        "room_rent_cap_per_day": {"clause": "4.2", "page": 2},
        "proportionate_deduction": {"clause": "4.3", "page": 2},
        "proportionate_categories": {"clause": "4.3", "page": 2},
        "sub_limits.pharmacy": {"clause": "6.1", "page": 4},
        "copay_pct": {"clause": "5", "page": 3},
        "tax_payable": {"clause": "8", "page": 5},
        "non_payable": {"clause": "7", "page": 5},
    }


def _publish(reg, policy=None, *, rule_id="demo-policy", market="IN", effective_from="2027-01-01",
             effective_to=None, source="Synthetic Policy Schedule", licence="internal-reviewed",
             title=None, payer=None, product=None, tenant=None, author="author-a", reviewer="reviewer-b",
             approver="approver-c", version=None):
    return publish_schedule(
        reg, policy or _policy(), rule_id=rule_id, market=market, author=author, reviewer=reviewer,
        approver=approver, source=source, licence=licence, effective_from=effective_from,
        effective_to=effective_to, title=title, payer=payer, product=product, tenant=tenant,
        provenance=_prov(), version=version,
    )


def test_engine_uses_registry_and_cites_every_conclusion(tmp_path):
    reg = RuleRegistry(tmp_path / "rules.json")
    rec = _publish(reg, effective_from="2027-01-01")
    out = estimate_bill(_bill(), registry=reg, market="IN", as_of="2027-02-01")
    assert out["estimate"] is True and out["label"] == "estimate"
    assert out["status"] == "estimated" and out["conflict"] is False
    assert "decision" not in out
    assert out["policy"]["registered"] is True
    assert out["policy"]["version"] == rec["version"] == "1"
    assert out["policy"]["source"] == "Synthetic Policy Schedule"
    assert out["policy"]["effective_from"] == "2027-01-01"
    assert out["policy"]["effective_date"] == "2027-01-01"
    assert out["totals"]["payable"] > 0

    # Every step cites source, version, clause and effective date.
    by_step = {s["step"]: s for s in out["steps"]}
    for step in out["steps"]:
        c = step["citation"]
        assert c["source"] == "Synthetic Policy Schedule"
        assert c["version"] == "1"
        assert c["clause"] and c["effective_from"] == "2027-01-01" and c["effective_date"] == "2027-01-01"
        assert step["clause"] == c["clause"]
        assert step["version"] == "1" and step["effective_date"] == "2027-01-01"
    assert by_step["room rent cap"]["citation"]["clause"] == "4.2"
    assert by_step["room rent cap"]["citation"]["page"] == 2
    assert by_step["proportionate deduction"]["citation"]["clause"] == "4.3"
    assert by_step["sub-limit: pharmacy"]["citation"]["clause"] == "6.1"
    assert by_step["co-pay"]["citation"]["clause"] == "5"
    assert by_step["sum insured"]["citation"]["clause"] == "3.1"

    # Excluded lines cite too, keeping the clause from the policy's non-payable entry.
    excluded = out["excluded_lines"]
    assert [e["description"] for e in excluded] == ["Registration charges"]
    assert excluded[0]["citation"]["clause"] == "item 4 admin charges"
    assert excluded[0]["citation"]["source"] == "Synthetic Policy Schedule"
    assert excluded[0]["citation"]["version"] == "1"
    assert excluded[0]["citation"]["effective_date"] == "2027-01-01"
    for line in out["lines"]:
        assert line["citation"]["source"] == "Synthetic Policy Schedule" and line["citation"]["version"] == "1"

    # Interpretation terms each carry their own citation.
    term = out["policy_interpretation"]["terms"]["room_rent_cap_per_day"]
    assert term["value"] == 3500.0 and term["citation"]["clause"] == "4.2"
    assert out["policy_interpretation"]["status"] == "done" and out["policy_interpretation"]["fallback"] is False

    # The four stages are present and kept separate.
    stages = out["stages"]
    assert set(stages) == {"policy_interpretation", "eligibility", "benefit_calculation", "payment_authorisation"}
    assert stages["eligibility"]["status"] == "eligible" and stages["eligibility"]["eligible"] is True
    assert all(c["status"] == "pass" for c in stages["eligibility"]["checks"])
    assert all(c["citation"]["source"] and c["citation"]["version"] and c["citation"]["clause"] and
               c["citation"]["effective_date"] for c in stages["eligibility"]["checks"])
    assert stages["benefit_calculation"]["totals"]["payable"] == out["totals"]["payable"]
    assert stages["payment_authorisation"]["authorised"] is False
    assert stages["payment_authorisation"]["status"] == "not_authorised"
    assert stages["payment_authorisation"]["requires_human"] is True
    # Each stage is also exposed at top level.
    assert out["eligibility"] == stages["eligibility"]
    assert out["payment_authorisation"] == stages["payment_authorisation"]


def test_engine_effective_dates_choose_the_version_in_force_and_never_fall_back(tmp_path):
    reg = RuleRegistry(tmp_path / "rules.json")
    v1 = _publish(reg, _policy(copay_pct=10.0), effective_from="2027-01-01")
    v2 = _publish(reg, _policy(copay_pct=25.0), effective_from="2027-07-01")
    assert v1["version"] == "1" and v2["version"] == "2"

    early = estimate_bill(_bill(), registry=reg, market="IN", as_of="2027-03-01")
    late = estimate_bill(_bill(), registry=reg, market="IN", as_of="2027-08-01")
    assert early["policy"]["version"] == "1" and early["policy"]["effective_from"] == "2027-01-01"
    assert late["policy"]["version"] == "2" and late["policy"]["effective_from"] == "2027-07-01"
    assert early["totals"]["copay"] != late["totals"]["copay"]
    assert all(s["citation"]["version"] == "2" for s in late["steps"])
    assert all(s["citation"]["effective_from"] == "2027-07-01" for s in late["steps"])

    with pytest.raises(NoEffectiveRule):
        estimate_bill(_bill(), registry=reg, market="US", as_of="2027-08-01")
    with pytest.raises(NoEffectiveRule):
        estimate_bill(_bill(), registry=reg, market="IN", as_of="2026-12-31")
    with pytest.raises(NoEffectiveRule, match="missing-rule"):
        estimate_bill(_bill(), registry=reg, market="IN", as_of="2027-08-01", policy_ref="missing-rule")

    engine = PayerPolicyEngine(reg, market="IN")
    resolved = engine.resolve(as_of="2027-08-01")
    assert [r["version"] for r in resolved["rules"]] == ["2"]
    assert resolved["terms"]["copay_pct"]["value"] == 25.0


def test_conflicting_applicable_policies_create_a_person_routed_conflict_state(tmp_path):
    reg = RuleRegistry(tmp_path / "rules.json")
    _publish(reg, _policy(copay_pct=10.0), rule_id="policy-a", source="Insurer A schedule",
             effective_from="2027-01-01")
    _publish(reg, _policy(copay_pct=20.0), rule_id="policy-b", source="Insurer B schedule",
             effective_from="2027-01-01")
    out = estimate_bill(_bill(), registry=reg, market="IN", as_of="2027-03-01")
    assert out["status"] == "conflict" and out["state"] == "conflict"
    assert out["conflict"] is True and out["label"] == "conflict"
    assert out["requires_human"] is True
    assert out["human_queue"] == out["queue"] == "policy_conflict"
    assert out["routed_to"]["type"] == "human" and out["routed_to"]["queue"] == "policy_conflict"
    assert out["routed_to"]["assignee"] is None
    # No policy was chosen silently: no totals, lines or calculation steps.
    assert out["totals"] is None and out["lines"] == [] and out["steps"] == []
    assert out["conflict_terms"] == ["copay_pct"]
    conflict = out["conflicts"][0]
    assert conflict["term"] == "copay_pct"
    values = {v["value"]: v["citation"] for v in conflict["values"]}
    assert set(values) == {10.0, 20.0}
    assert values[10.0]["source"] == "Insurer A schedule" and values[20.0]["source"] == "Insurer B schedule"
    assert values[10.0]["version"] == "1" and values[10.0]["clause"] == "5"
    assert values[10.0]["effective_from"] == "2027-01-01"
    assert out["stages"]["policy_interpretation"]["status"] == "conflict"
    assert out["stages"]["eligibility"]["status"] == "blocked" and out["stages"]["eligibility"]["eligible"] is None
    assert out["stages"]["benefit_calculation"]["status"] == "blocked" and out["stages"]["benefit_calculation"]["totals"] is None
    assert out["stages"]["payment_authorisation"]["status"] == "not_authorised"
    assert out["stages"]["payment_authorisation"]["authorised"] is False
    assert out["stages"]["payment_authorisation"]["blocked_by_conflict"] is True


def test_payer_product_and_tenant_scope_select_only_applicable_policies(tmp_path):
    reg = RuleRegistry(tmp_path / "rules.json")
    _publish(reg, _policy(copay_pct=5.0), rule_id="payer-a", payer="PayerA", effective_from="2027-01-01")
    _publish(reg, _policy(copay_pct=15.0), rule_id="payer-b", payer="PayerB", effective_from="2027-01-01")
    a = estimate_bill(_bill(), registry=reg, market="IN", as_of="2027-03-01", payer="payera")
    assert a["status"] == "estimated" and a["policy"]["rule_id"] == "payer-a"
    assert a["policy_interpretation"]["terms"]["copay_pct"]["value"] == 5.0
    b = estimate_bill(_bill(), registry=reg, market="IN", as_of="2027-03-01", payer="PayerB")
    assert b["policy"]["rule_id"] == "payer-b"
    with pytest.raises(NoEffectiveRule):
        estimate_bill(_bill(), registry=reg, market="IN", as_of="2027-03-01", payer="PayerC")

    _publish(reg, _policy(room_rent_cap_per_day=2500.0), rule_id="product-a", payer="PayerP",
             product="Gold", effective_from="2027-01-01")
    gold = estimate_bill(_bill(), registry=reg, market="IN", as_of="2027-03-01", payer="PayerP", product="Gold")
    assert gold["status"] == "estimated" and gold["policy"]["rule_id"] == "product-a"
    with pytest.raises(NoEffectiveRule):
        estimate_bill(_bill(), registry=reg, market="IN", as_of="2027-03-01", payer="PayerP")
    plain = estimate_bill(_bill(), registry=reg, market="IN", as_of="2027-03-01", payer="PayerA")
    assert plain["policy"]["rule_id"] == "payer-a"

    _publish(reg, _policy(copay_pct=30.0), rule_id="tenant-a", tenant="tenant-a", effective_from="2027-01-01")
    scoped = estimate_bill(_bill(), registry=reg, market="IN", as_of="2027-03-01", tenant="tenant-a")
    assert scoped["policy"]["rule_id"] == "tenant-a" and scoped["status"] == "estimated"


def test_eligibility_waiting_period_is_separate_and_cited(tmp_path):
    reg = RuleRegistry(tmp_path / "rules.json")
    policy = _policy(
        version="ped-1",
        waiting_periods=[{"name": "90-day initial wait", "match": "cataract", "days": 90, "clause": "2.1"}],
        pre_existing={"conditions": ["diabetes"], "waiting_months": 24, "clause": "2.2"},
    )
    _publish(reg, policy, rule_id="ped-policy", effective_from="2026-01-01")
    bill = {"items": [{"description": "Cataract surgery", "category": "surgery", "amount": 30000.0}], "tax": 0.0}
    out = estimate_bill(bill, registry=reg, market="IN", as_of="2026-02-01",
                        admission_date="2026-02-01", policy_start="2026-01-01")
    assert out["status"] == "ineligible" and out["eligibility"]["eligible"] is False
    assert out["eligibility"]["restricted"] is True and out["requires_human"] is True
    check = next(c for c in out["eligibility"]["checks"] if c["check"].startswith("waiting_period"))
    assert check["status"] == "fail" and check["citation"]["clause"] == "2.1"
    assert check["citation"]["source"] == "Synthetic Policy Schedule" and check["citation"]["effective_date"] == "2026-01-01"
    waiting_step = next(s for s in out["steps"] if s["step"].startswith("waiting period"))
    assert waiting_step["citation"]["clause"] == "2.1"
    assert out["benefit_calculation"]["totals"]["payable"] == 0.0
    assert out["benefit_calculation"]["status"] == "done"
    # Eligibility does not authorise payment.
    assert out["payment_authorisation"]["authorised"] is False

    after = estimate_bill(bill, registry=reg, market="IN", as_of="2026-06-01",
                          admission_date="2026-06-01", policy_start="2026-01-01")
    assert after["eligibility"]["eligible"] is True and after["status"] == "estimated"
    assert after["benefit_calculation"]["totals"]["payable"] == 27000.0   # 30,000 less 10% co-pay

    diabetes_bill = {"items": [{"description": "Diabetes management", "category": "package", "amount": 5000.0}], "tax": 0.0}
    restricted = estimate_bill(diabetes_bill, registry=reg, market="IN", as_of="2026-06-01",
                               admission_date="2026-06-01", policy_start="2026-01-01")
    assert restricted["eligibility"]["eligible"] is False
    pre = next(c for c in restricted["eligibility"]["checks"] if c["check"] == "pre_existing_waiting_period")
    assert pre["status"] == "fail" and pre["citation"]["clause"] == "2.2"
    # A known-negative history entry disables the pre-existing exclusion for that condition.
    cleared = estimate_bill(diabetes_bill, registry=reg, market="IN", as_of="2026-06-01",
                            admission_date="2026-06-01", policy_start="2026-01-01", history={"diabetes": False})
    assert cleared["eligibility"]["eligible"] is True and cleared["totals"]["payable"] == 4500.0


def test_intake_policy_calc_uses_registry_and_returns_conflict_state(tmp_path, monkeypatch):
    from codingict import api
    reg = RuleRegistry(tmp_path / "rules.json")
    monkeypatch.setenv("CODINGICT_RULE_REGISTRY", str(tmp_path / "rules.json"))
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    _publish(reg, _policy(), rule_id="demo-rule", effective_from="2027-01-01")
    c = TestClient(api.app)
    r = c.post("/intake/policy-calc", json={"bill": _bill(), "policy_ref": "demo-rule", "as_of": "2027-02-01"})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "estimated" and out["policy"]["registered"] is True
    assert out["stages"]["policy_interpretation"]["status"] == "done"
    assert out["stages"]["payment_authorisation"]["authorised"] is False

    _publish(reg, _policy(copay_pct=20.0), rule_id="demo-rule-2", effective_from="2027-01-01")
    r2 = c.post("/intake/policy-calc", json={"bill": _bill(), "as_of": "2027-02-01", "use_registry": True})
    assert r2.status_code == 200, r2.text
    conflict = r2.json()
    assert conflict["status"] == "conflict" and conflict["requires_human"] is True
    assert conflict["routed_to"]["queue"] == "policy_conflict" and conflict["totals"] is None


def test_policy_registry_http_routes_are_admin_only_and_drive_lifecycle(tmp_path, monkeypatch):
    from codingict import api
    monkeypatch.setattr(api, "BACKEND_TOKEN", "t")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    api.ws.cache_clear()
    monkeypatch.setenv("ADMIN_EMAILS", "boss@example.com,second@example.com,third@example.com")
    monkeypatch.setenv("APPROVED_EMAILS", "coder@example.com")
    monkeypatch.setenv("CODINGICT_RULE_REGISTRY", str(tmp_path / "rules.json"))
    c = TestClient(api.app)
    token = {"x-backend-token": "t"}
    for email in ("boss@example.com", "second@example.com", "third@example.com", "coder@example.com"):
        c.post("/auth/users/login", json={"email": email, "name": email, "provider": "google", "verified": True},
               headers=token)
    admin = {**token, "x-user-email": "boss@example.com"}
    second = {**token, "x-user-email": "second@example.com"}
    third = {**token, "x-user-email": "third@example.com"}
    coder = {**token, "x-user-email": "coder@example.com"}
    rule = {
        "id": "http-policy", "market": "IN", "kind": "policy_schedule", "title": "HTTP policy",
        "source": "HTTP synthetic schedule", "licence": "internal-reviewed", "effective_from": "2027-01-01",
        "content": {"policy": _policy(), "provenance": _prov()},
    }
    assert c.get("/policy-registry/status", headers=coder).status_code == 403
    assert c.get("/policy-registry/rules", headers=coder).status_code == 403
    assert c.post("/policy-registry/drafts", json={"rule": rule}, headers=coder).status_code == 403
    assert c.get("/policy-registry/rules", headers=token).status_code == 403      # no identity at all
    assert c.get("/policy-registry/rules").status_code == 401                     # no backend token

    draft = c.post("/policy-registry/drafts", json={"rule": rule}, headers=admin)
    assert draft.status_code == 200, draft.text
    ref = draft.json()["record_id"]
    assert draft.json()["status"] == "draft"
    assert c.get(f"/policy-registry/rules/{ref}", headers=admin).json()["status"] == "draft"
    assert c.get("/policies/registry/rules", headers=admin).status_code == 200
    assert c.post(f"/policy-registry/{ref}/submit-review", headers=coder).status_code == 403
    # The reviewer and approver are the signed-in admins who make the calls; a name in the body is refused.
    assert c.post(f"/policy-registry/{ref}/submit-review", json={"reviewer": "reviewer-b"}, headers=admin).status_code == 422
    assert c.post(f"/policy-registry/{ref}/submit-review", headers=second).json()["status"] == "review"
    assert c.post(f"/policy-registry/{ref}/approve", headers=third).json()["status"] == "approved"
    published = c.post(f"/policy-registry/{ref}/publish", headers=admin)
    assert published.status_code == 200, published.text
    assert published.json()["status"] == "published"

    eff = c.get("/policy-registry/effective?market=IN&as_of=2027-03-01", headers=admin)
    assert eff.status_code == 200 and [r["record_id"] for r in eff.json()["rules"]] == [ref]
    assert c.get("/policy-registry/effective?market=US&as_of=2027-03-01", headers=admin).json()["rules"] == []
    # The published rule now backs the bill estimate HTTP path.
    out = c.post("/intake/policy-calc", json={"bill": _bill(), "as_of": "2027-03-01"}, headers=coder)
    assert out.status_code == 200, out.text
    assert out.json()["status"] == "estimated"
    assert out.json()["policy"]["record_id"] == ref
    assert c.post("/policy-registry/drafts", json={"rule": {**rule, "id": "bad", "source": ""}},
                  headers=admin).status_code == 422
    api.ws.cache_clear()
