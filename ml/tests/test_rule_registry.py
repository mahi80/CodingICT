"""Rule registry: provenance, review lifecycle, effective dates, history and strict market isolation."""

from __future__ import annotations

import pytest

from codingict.policies import (
    NoEffectiveRule,
    RegistryError,
    RuleApprovalError,
    RuleImmutableError,
    RuleRegistry,
)


def _rule(**over):
    base = {
        "id": "us-demo-edit",
        "market": "US",
        "title": "Demo payer requires modifier",
        "kind": "claim_edit",
        "source": "Demo Payer Companion Guide section 4.2",
        "licence": "internal-reviewed",
        "effective_from": "2027-01-01",
        "content": {"severity": "review", "rule": "modifier required"},
    }
    base.update(over)
    if "license" in over:
        base.pop("licence", None)
    return base


def _publish(reg, rule, author="author-a", reviewer="reviewer-b", approver="approver-c", **kw):
    rec = reg.create_draft(rule, author, **kw)
    reg.submit_review(rec["record_id"], reviewer)
    reg.approve(rec["record_id"], approver)
    return reg.publish(rec["record_id"])


def test_registry_requires_source_licence_effective_dates_and_market(tmp_path):
    reg = RuleRegistry(tmp_path)
    for field in ("source", "licence", "effective_from", "market", "title"):
        bad = _rule()
        bad.pop(field)
        with pytest.raises(RegistryError):
            reg.create_draft(bad, "author-a")
    with pytest.raises(RegistryError):
        reg.create_draft(_rule(effective_from="2027-13-40"), "author-a")
    with pytest.raises(RegistryError):
        reg.create_draft(_rule(effective_from="2027-02-01", effective_to="2027-01-01"), "author-a")
    with pytest.raises(ValueError):
        reg.create_draft(_rule(market="XX"), "author-a")
    with pytest.raises(RegistryError):
        reg.create_draft(_rule(), "")


def test_registry_lifecycle_requires_independent_review_and_approval(tmp_path):
    reg = RuleRegistry(tmp_path)
    rec = reg.create_draft(_rule(), "author-a")
    assert rec["status"] == "draft" and rec["author"] == "author-a"
    assert reg.effective("US", "2027-06-01") == []  # drafts are never effective

    with pytest.raises(RuleApprovalError):
        reg.submit_review(rec["record_id"], "author-a")
    reg.submit_review(rec["record_id"], "reviewer-b")
    with pytest.raises(RuleApprovalError):
        reg.approve(rec["record_id"], "author-a")
    reg.approve(rec["record_id"], "approver-c")
    published = reg.publish(rec["record_id"])
    assert published["status"] == "published"
    assert published["reviewer"] == "reviewer-b" and published["approver"] == "approver-c"
    assert published["published_at"]

    with pytest.raises(RuleImmutableError):
        reg.update_draft(rec["record_id"], source="changed after publication")
    assert reg.get(rec["record_id"])["source"] == "Demo Payer Companion Guide section 4.2"

    # Reopening it is impossible; only a new version can change content.
    with pytest.raises(RegistryError):
        reg.submit_review(rec["record_id"], "reviewer-b")


def test_registry_effective_dates_supersession_history_and_retirement(tmp_path):
    reg = RuleRegistry(tmp_path / "rules.json")
    v1 = _publish(reg, _rule(effective_from="2027-01-01", title="Version one"))
    assert reg.effective("US", "2026-12-31") == []
    assert [r["record_id"] for r in reg.effective("US", "2027-01-01")] == [v1["record_id"]]

    draft = reg.revise(v1["record_id"], {"title": "Version two", "effective_from": "2027-07-01",
                                         "content": {"severity": "deny"}}, author="author-d")
    assert draft["status"] == "draft" and draft["version"] == "2" and draft["supersedes"] == v1["record_id"]
    reg.submit_review(draft["record_id"], "reviewer-e")
    reg.approve(draft["record_id"], "approver-f")
    v2 = reg.publish(draft["record_id"])
    assert v2["status"] == "published" and v2["content"] == {"severity": "deny"}

    old = reg.get(v1["record_id"])
    assert old["status"] == "superseded" and old["superseded_by"] == v2["record_id"]
    assert old["effective_to"] == "2027-06-30"
    assert old["content"] == {"severity": "review", "rule": "modifier required"}  # content untouched
    assert [r["record_id"] for r in reg.effective("US", "2027-06-30")] == [v1["record_id"]]
    assert [r["record_id"] for r in reg.effective("US", "2027-07-01")] == [v2["record_id"]]

    # A new version cannot start before an already published version of the same rule.
    earlier = reg.revise(v2["record_id"], {"effective_from": "2027-03-01"}, author="author-d")
    reg.submit_review(earlier["record_id"], "reviewer-e")
    reg.approve(earlier["record_id"], "approver-f")
    with pytest.raises(RegistryError):
        reg.publish(earlier["record_id"])

    retired = reg.retire(v2["record_id"], "ops-admin", "pilot ended", effective_to="2027-09-30")
    assert retired["status"] == "retired" and retired["effective_to"] == "2027-09-30"
    assert [r["record_id"] for r in reg.effective("US", "2027-09-30")] == [v2["record_id"]]
    assert reg.effective("US", "2027-10-01") == []

    # Persistence round-trip: a new object reads the same lifecycle and history.
    again = RuleRegistry(tmp_path / "rules.json")
    assert again.get(v1["record_id"])["status"] == "superseded"
    assert [r["record_id"] for r in again.effective("US", "2027-03-01")] == [v1["record_id"]]
    assert again.status()["records"] == 3


def test_registry_never_falls_back_to_another_market(tmp_path):
    reg = RuleRegistry(tmp_path)
    _publish(reg, _rule(id="us-only-rule", market="US", effective_from="2027-01-01"))
    # An India request returns nothing/raises; it never returns the US rule.
    assert reg.effective("IN", "2027-06-01") == []
    res = reg.resolve("IN", "2027-06-01")
    assert res == {"market": "IN", "as_of": "2027-06-01", "rules": [], "fallback": False}
    with pytest.raises(NoEffectiveRule, match="IN"):
        reg.resolve("IN", "2027-06-01", require=True)
    with pytest.raises(NoEffectiveRule):
        reg.resolve("IN", "2027-06-01", rule_id="us-only-rule", require=True)

    # An India record exists on its own date, with its own source/licence; the US id namespace stays separate.
    _publish(reg, _rule(id="in-only-rule", market="IN", source="Demo India schedule",
                        licence="internal-reviewed", effective_from="2027-04-01"))
    assert [r["id"] for r in reg.effective("IN", "2027-06-01")] == ["in-only-rule"]
    assert [r["id"] for r in reg.effective("US", "2027-06-01")] == ["us-only-rule"]
    assert reg.effective("IN", "2027-03-31") == []

    # Reusing another market's rule id is rejected rather than aliasing across markets.
    with pytest.raises(RegistryError, match="belongs to market"):
        reg.create_draft(_rule(id="us-only-rule", market="IN"), "author-a")
    with pytest.raises(ValueError):
        reg.effective("EU", "2027-06-01")


def test_registry_update_draft_before_review_and_market_aliases(tmp_path):
    reg = RuleRegistry(tmp_path)
    rec = reg.create_draft(_rule(market="india", license="CC-BY-4.0"), "author-a")
    assert rec["market"] == "IN" and rec["licence"] == "CC-BY-4.0"
    assert rec["version"] == "1" and rec["record_id"] == "us-demo-edit@1"
    updated = reg.update_draft(rec["record_id"], license="proprietary", source="Updated schedule",
                               effective_to="2027-12-31")
    assert updated["licence"] == "proprietary" and updated["effective_to"] == "2027-12-31"
    with pytest.raises(RegistryError):
        reg.update_draft(rec["record_id"], market="US")
