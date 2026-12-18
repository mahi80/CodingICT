"""Plan §13: every coded encounter belongs to a canonical case; follow-ups share it; old encounters are backfilled."""
from __future__ import annotations

from test_pipeline import _workspace, pipe  # noqa: F401  (shared fixture)

from codingict import market
from codingict.case_registry import CaseRegistry, attach_encounter, backfill_encounters
from codingict.queries import answer


def _reg(ws):
    return CaseRegistry(ws.root / "case_registry.sqlite", ws.tenant)


def test_a_coded_encounter_gets_a_case_with_its_date_and_payer(pipe, tmp_path):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    market.set_market(tmp_path, "US", "admin@x")
    eid = ws.submit(encs[0].text, "autonomous-coding", None, "coder@x", "demo-payer-a", "2026-11-03")["encounter_id"]
    cid = attach_encounter(ws, eid, "coder@x", "demo-payer-a", "2026-11-03")
    c = _reg(ws).get(cid)
    assert (c["market"], c["payer"], str(c["service_date"]), c["setting"]) == ("US", "demo-payer-a", "2026-11-03", "outpatient")
    assert c["metadata"]["organisation_verified"] is False
    assert [link["source"] for link in c["links"]] == ["encounter"]
    assert attach_encounter(ws, eid, "coder@x", None, None) == cid  # re-attaching is a no-op


def test_no_market_chosen_leaves_the_encounter_unlinked(pipe, tmp_path):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    eid = ws.submit(encs[0].text, "autonomous-coding")["encounter_id"]
    assert attach_encounter(ws, eid, "coder@x", None, None) is None


def test_a_provider_reply_follow_up_joins_the_original_case(pipe, tmp_path):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    market.set_market(tmp_path, "US", "admin@x")
    eid = next(e for e in (ws.submit(x.text, "autonomous-coding", None, "coder@x", None, "2026-11-04")["encounter_id"]
                           for x in encs[1:40]) if ws.view(e)["status"] == "pending_review")
    cid = attach_encounter(ws, eid, "coder@x", None, "2026-11-04")
    ws.review(eid, "reject", note="Please document laterality", reviewer="coder@x")
    out = answer(ws, eid, "Right knee osteoarthritis, primary.", "dr@x")
    assert _reg(ws).case_of("encounter", out["follow_up"]) == cid


def test_backfill_links_old_encounters_once_and_follow_ups_share_the_case(pipe, tmp_path):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    a = ws.submit(encs[2].text, "autonomous-coding", None, "c@x", None, "2026-10-01")["encounter_id"]
    b = ws.submit(encs[3].text, "autonomous-coding", None, "c@x", None, "2026-10-02")["encounter_id"]
    ws._event(b, "AddendumAttached", {"parent": a, "reply_chars": 10}, "dr@x")
    market.set_market(tmp_path, "US", "admin@x")
    assert backfill_encounters(ws) == {"encounter": 2, "already_linked": 0}
    reg = _reg(ws)
    assert reg.case_of("encounter", a) == reg.case_of("encounter", b) is not None
    assert str(reg.get(reg.case_of("encounter", a))["service_date"]) == "2026-10-01"
    assert backfill_encounters(ws) == {"encounter": 0, "already_linked": 2}
