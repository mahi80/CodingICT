"""Milestone 4: documentation gaps with neutral provider-query drafts; the note itself is never changed."""
from __future__ import annotations

from codingict.intelligence.documentation import find_gaps
from codingict.intelligence.orchestrator import decide, PlanStep
from codingict.intelligence.schemas import Decision


def _c(code, text, note):
    i = note.index(text)
    return {"code": code, "evidence": [{"start": i, "end": i + len(text), "text": text}]}


def test_high_impact_unspecified_code_gets_a_neutral_query():
    note = "ASSESSMENT: heart failure, stable on diuretics."
    g = find_gaps(note, [_c("I50.9", "heart failure", note)])
    spec = [x for x in g if x["kind"] == "specificity"][0]
    assert spec["severity"] == "query"
    q = spec["query"]
    assert "Other (please specify)" in q and "Clinically undetermined" in q and "does not suggest" in q
    assert "pay" not in q.lower() and "reimburse" not in q.lower()       # no payment talk in a query


def test_low_impact_unspecified_code_is_advice_only():
    note = "ASSESSMENT: hyperlipidemia, on statin."
    g = find_gaps(note, [_c("E78.5", "hyperlipidemia", note)])
    assert all(x["severity"] == "advisory" for x in g)


def test_laterality_conflict_and_uncertain():
    note = "ASSESSMENT: osteoarthritis of knee. Probable type 1 diabetes. Type 2 diabetes on metformin."
    codes = [_c("M17.10", "osteoarthritis of knee", note), _c("E10.9", "type 1 diabetes", note),
             _c("E11.9", "Type 2 diabetes", note)]
    kinds = {(x["kind"], x["code"]) for x in find_gaps(note, codes)}
    assert ("laterality", "M17.10") in kinds and ("uncertain", "E10.9") in kinds and ("conflict", "E10.9+E11.9") in kinds
    sided = "ASSESSMENT: osteoarthritis of right knee."
    assert not [x for x in find_gaps(sided, [_c("M17.10", "osteoarthritis of right knee", sided)]) if x["kind"] == "laterality"]


def test_blocking_gaps_mean_needs_documentation():
    step = PlanStep(tool="documentation_gap_detector", input={}, why="x")
    out = {"gaps": [{"kind": "laterality", "code": "M17.10", "severity": "query", "detail": "knee without side"}],
           "blocking": 1}
    d, reasons = decide({"status": "finalized"}, [(step, out, None)], "2026-12-01")
    assert d == Decision.NEEDS_DOCUMENTATION and "laterality" in reasons[0]
    adv = {"gaps": [{"kind": "specificity", "code": "E78.5", "severity": "advisory", "detail": "x"}], "blocking": 0}
    assert decide({"status": "finalized"}, [(step, adv, None)], "2026-12-01")[0] == Decision.READY_FOR_AUTHORIZED_WORKFLOW


def test_specificity_query_quotes_the_whole_sentence_not_a_span_across_sentences():
    from codingict.intelligence.documentation import find_gaps
    note = "ASSESSMENT: Osteoarthritis of knee, worsening pain. Heart failure, stable on furosemide. PLAN: PT."
    s = note.index("worsening")
    e = note.index("failure") + len("failure")
    g = next(x for x in find_gaps(note, [{"code": "I50.9", "evidence": [{"start": s, "end": e, "text": note[s:e]}]}])
             if x["kind"] == "specificity")
    assert "  - Heart failure, stable on furosemide" in g["query"] and "worsening pain" not in g["query"]
