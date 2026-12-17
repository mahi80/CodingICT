import copy

import pytest

from codingict.policies import (
    ApprovalError,
    PolicyImmutableError,
    PolicyStore,
    apply_rules,
    detailed_estimate,
    ingest_schedule,
    simulate,
)


def _policy(**over):
    p = {
        "sum_insured": 100000.0, "used_sum_insured": 0.0, "copay_pct": 0.0,
        "room_rent_cap_per_day": 5000.0, "proportionate_deduction": False,
        "proportionate_categories": [], "sub_limits": {}, "non_payable": [], "tax_payable": True,
        "source": "test schedule", "version": "v1",
    }
    p.update(over)
    return p


def _bill():
    return {
        "items": [
            {"description": "Room Rent (2 days)", "category": "room", "amount": 10000.0},
            {"description": "Consultation", "category": "consultation", "amount": 5000.0},
            {"description": "Pharmacy", "category": "pharmacy", "amount": 3000.0},
        ],
        "tax": 0.0, "bill_total": 18000.0,
    }


def _publish(store, policy, version="v1", author="policy-author", approver="policy-approver"):
    rec = store.create_draft(policy, author, version=version)
    store.submit_review(version)
    store.approve(version, approver)
    return store.publish(version, approver)


def test_P1_published_policy_is_immutable_and_only_superseded(tmp_path):
    store = PolicyStore(tmp_path)
    rec = _publish(store, _policy())
    assert rec["status"] == "published"
    with pytest.raises(PolicyImmutableError):
        store.update_draft("v1", policy=_policy(sum_insured=1))
    assert store.get("v1")["policy"]["sum_insured"] == 100000.0

    draft = store.revise("v1", _policy(sum_insured=150000.0), author="policy-author", version="v2")
    assert draft["status"] == "draft" and draft["supersedes"] == "v1"
    assert store.get("v1")["status"] == "published"
    store.submit_review("v2")
    store.approve("v2", "policy-approver")
    v2 = store.publish("v2", "policy-approver")
    assert v2["status"] == "published"
    old = store.get("v1")
    assert old["status"] == "superseded" and old["superseded_by"] == "v2"
    assert old["policy"]["sum_insured"] == 100000.0  # published content never changed
    assert store.published()["version"] == "v2"

    # A superseded version cannot be edited either, nor can the published one be republished under the same id.
    with pytest.raises(PolicyImmutableError):
        store.update_draft("v1", policy=_policy())


def test_P2_approver_must_differ_from_author(tmp_path):
    store = PolicyStore(tmp_path)
    store.create_draft(_policy(), "policy-author", version="v1")
    store.submit_review("v1")
    with pytest.raises(ApprovalError):
        store.approve("v1", "policy-author")
    assert store.get("v1")["status"] == "review"
    store.approve("v1", "policy-approver")
    with pytest.raises(ApprovalError):
        store.publish("v1", "policy-author")
    assert store.get("v1")["status"] == "approved"
    assert store.publish("v1", "policy-approver")["status"] == "published"
    # A fresh draft with the same author cannot be approved by the same author even if re-submitted.
    store.create_draft(_policy(), "policy-approver", version="v2")
    store.submit_review("v2")
    with pytest.raises(ApprovalError):
        store.approve("v2", "policy-approver")


def test_P3_estimate_shows_inputs_clause_formula_rounding_and_excluded_lines():
    bill = _bill()
    bill["items"].append({"description": "Registration charges", "category": "other", "amount": 500.0})
    bill["bill_total"] = 18500.0
    pol = _policy(non_payable=[{"match": "registration", "clause": "item 4"}])
    res = detailed_estimate(bill, pol, provenance={"sum_insured": {"clause": "3.1", "page": 1}})
    assert res["estimate"] is True and res["label"] == "estimate"
    assert "decision" not in res
    assert "Not a claim decision" in res["disclaimer"]
    assert res["inputs"]["bill_items"][0]["description"] == "Room Rent (2 days)"
    assert res["inputs"]["policy"]["sum_insured"] == 100000.0
    assert res["rounding"]["decimals"] == 2 and "half" in res["rounding"]["mode"].lower()
    assert res["provenance"]["sum_insured"]["clause"] == "3.1"
    assert [l["description"] for l in res["excluded_lines"]] == ["Registration charges"]
    assert "item 4" in res["excluded_lines"][0]["reasons"][0]
    assert res["steps"] and all(s.get("formula") and s.get("clause") for s in res["steps"])
    assert res["clauses"]["non-payable items"] == "test schedule"


def test_P4_simulation_matches_hand_recalculation():
    bill = _bill()
    base = _policy(room_rent_cap_per_day=5000.0)
    changed = _policy(room_rent_cap_per_day=4000.0)
    # Hand: room 10,000 / 2 days = 5,000/day.
    #   base cap 5,000 -> room allowed 10,000 -> total 10,000 + 5,000 + 3,000 = 18,000
    #   changed cap 4,000 -> room limited to 2 x 4,000 = 8,000 -> total 16,000; no proportionate cut
    b = detailed_estimate(bill, base)
    c = detailed_estimate(bill, changed)
    assert b["totals"]["payable"] == 18000.0 and c["totals"]["payable"] == 16000.0

    sim = simulate({"version": "v2", "policy": changed}, [{"id": "b1", **bill}],
                   baseline={"version": "v1", "policy": base})
    assert sim["version"] == "v2" and sim["baseline_version"] == "v1"
    row = sim["bills"][0]
    assert row["bill_id"] == "b1"
    assert row["payable"] == 16000.0 and row["baseline_payable"] == 18000.0
    assert row["delta"] == -2000.0 and sim["total_delta"] == -2000.0
    assert sim["label"] == "estimate" and "decision" not in sim
    assert sim["total_payable"] == 16000.0 and sim["baseline_total_payable"] == 18000.0
    assert row["estimate"]["totals"]["payable"] == 16000.0


def test_P5_estimate_labelled_estimate_never_decision(tmp_path):
    store = PolicyStore(tmp_path)
    rec = _publish(store, _policy())
    res = detailed_estimate(_bill(), rec["policy"])
    assert res["label"] == "estimate" and res["estimate"] is True
    assert "decision" not in res
    assert "Not a claim decision" in res["disclaimer"]
    sim = simulate(rec, [_bill()])
    assert sim["estimate"] is True and sim["label"] == "estimate" and "decision" not in sim


def test_schedule_ingest_links_every_value_to_clause_and_page():
    text = """
    # Policy schedule
    Sum insured: 500000 | clause 3.1 | page 1
    Room rent cap per day: 5000 | clause 4.2 | page 2
    Co-pay: 10% | clause 5 | page 3
    Proportionate deduction: yes | clause 4.3 | page 2
    Sub-limit pharmacy: 8000 | clause 6.1 | page 4
    Non-payable: Registration charges; Diet charges | clause 7 | page 5
    """
    data = ingest_schedule(text, source="demo schedule")
    p = data["policy"]
    assert p["sum_insured"] == 500000 and p["room_rent_cap_per_day"] == 5000
    assert p["copay_pct"] == 10 and p["proportionate_deduction"] is True
    assert p["sub_limits"]["pharmacy"] == 8000
    assert [x["match"] for x in p["non_payable"]] == ["Registration charges", "Diet charges"]
    prov = data["provenance"]
    assert prov["sum_insured"] == {"clause": "3.1", "page": 1, "raw": "Sum insured: 500000 | clause 3.1 | page 1"}
    assert prov["sub_limits.pharmacy"]["clause"] == "6.1" and prov["sub_limits.pharmacy"]["page"] == 4
    assert prov["non_payable"]["clause"] == "7" and prov["non_payable"]["page"] == 5
    # The ingested policy drives the deterministic calculator and its estimate carries the provenance.
    bill = _bill()
    bill["items"].append({"description": "Registration charges", "category": "other", "amount": 500.0})
    res = detailed_estimate(bill, p, provenance=prov)
    assert res["totals"]["payable"] < res["totals"]["billed"]
    assert res["provenance"]["copay_pct"]["clause"] == "5"


def test_extra_rules_waiting_pre_existing_sublimits_and_package_tariffs():
    bill = {"items": [{"description": "Cataract surgery", "category": "surgery", "amount": 30000.0}], "tax": 0.0}
    pol = _policy(waiting_periods=[{"match": "cataract", "days": 90, "clause": "2.1"}])
    within = apply_rules(bill, pol, admission_date="2026-02-01", policy_start="2026-01-01")
    assert within["totals"]["payable"] == 0.0 and within["excluded_lines"][0]["description"] == "Cataract surgery"
    assert any("waiting period" in s["step"] and s["clause"] == "2.1" for s in within["steps"])
    after = apply_rules(bill, pol, admission_date="2026-06-01", policy_start="2026-01-01")
    assert after["totals"]["payable"] == 30000.0

    bill2 = {"items": [{"description": "Diabetes management package", "category": "package", "amount": 5000.0}], "tax": 0.0}
    pol2 = _policy(pre_existing={"conditions": ["diabetes"], "waiting_months": 24, "clause": "2.2"})
    assert apply_rules(bill2, pol2, admission_date="2026-06-01", policy_start="2026-01-01")["totals"]["payable"] == 0.0
    assert apply_rules(bill2, pol2, admission_date="2028-06-01", policy_start="2026-01-01")["totals"]["payable"] == 5000.0

    bill3 = {"items": [{"description": "ICU charges", "category": "icu", "amount": 60000.0}], "tax": 0.0}
    r3 = apply_rules(bill3, _policy(icu_sublimit=40000.0, icu_sublimit_clause="6.5"))
    assert r3["totals"]["payable"] == 40000.0
    assert any("ICU" in s["step"] and s["clause"] == "6.5" for s in r3["steps"])

    bill4 = {"items": [{"description": "Cardiac stent", "category": "cardiology", "amount": 80000.0}], "tax": 0.0}
    pol4 = _policy(disease_sublimits=[{"match": "stent", "limit": 50000.0, "clause": "6.3"}])
    r4 = apply_rules(bill4, pol4)
    assert r4["totals"]["payable"] == 50000.0
    assert any("disease sub-limit" in s["step"] and s["clause"] == "6.3" for s in r4["steps"])

    bill5 = {"items": [{"description": "Cataract package", "category": "surgery", "amount": 30000.0}], "tax": 0.0}
    pol5 = _policy(package_tariffs=[{"match": "cataract package", "tariff": 25000.0, "clause": "8.1"}])
    r5 = apply_rules(bill5, pol5)
    assert r5["totals"]["payable"] == 25000.0
    assert any("package tariff" in s["step"] and s["clause"] == "8.1" for s in r5["steps"])
    assert r5["estimate"] is True and r5["label"] == "estimate" and "decision" not in r5
