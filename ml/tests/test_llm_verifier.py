"""Milestone 2: the LLM's objections are checked by explicit rules; by default they still send claims to a person."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from codingict import llm as llm_mod
from codingict.intelligence.verifier import verify

CASES = {c["key"]: c["text"] for c in json.loads(
    (Path(__file__).resolve().parents[2] / "data/demo/showcase/cases.json").read_text())["cases"]}


def _by_code(r):
    return {o["code"]: o for o in r["objections"]}


def test_v3_insulin_and_v4_as_written_on_the_endocrine_case():
    r = verify(CASES["auto-endocrine"], ["E11.29", "N18.31", "Z79.4"],
               {"unsupported_codes": ["Z79.4"], "missing_codes": ["E11.22"], "em_agree": True})
    o = _by_code(r)
    assert o["Z79.4"]["outcome"] == "rejected" and o["Z79.4"]["rule"] == "V3" and "insulin" in o["Z79.4"]["quote"]
    assert o["E11.22"]["outcome"] == "rejected" and o["E11.22"]["rule"] == "V4"
    assert r["all_rejected"] and r["standing"] == []


def test_v2_uncertain_diagnosis_is_not_added():
    r = verify(CASES["bill-estimate"], ["E11.21", "E78.00"], {"missing_codes": ["I10"], "em_agree": True})
    assert _by_code(r)["I10"]["rule"] == "V2" and r["all_rejected"]


def test_v2_does_not_apply_when_the_condition_is_also_stated_plainly():
    note = "ASSESSMENT: Probable high blood pressure last visit. Today: essential hypertension, start lisinopril."
    r = verify(note, ["E11.9"], {"missing_codes": ["I10"], "em_agree": True})
    assert _by_code(r)["I10"]["outcome"] == "unresolved" and not r["all_rejected"]


def test_v3_confirms_the_objection_for_type_1_only():
    note = "MEDICATIONS: insulin lispro with meals\nASSESSMENT: type 1 diabetes"
    r = verify(note, ["E10.9", "Z79.4"], {"unsupported_codes": ["Z79.4"], "em_agree": True})
    assert _by_code(r)["Z79.4"]["outcome"] == "confirmed" and r["standing"] == ["unsupported Z79.4"]


def test_no_insulin_in_medications_leaves_it_to_a_person():
    note = "MEDICATIONS: metformin\nPLAN: discussed insulin if A1c rises"
    r = verify(note, ["E11.9", "Z79.4"], {"unsupported_codes": ["Z79.4"], "em_agree": True})
    assert _by_code(r)["Z79.4"]["outcome"] == "unresolved"


def test_em_disagreement_always_stands_and_empty_verdict_is_not_all_rejected():
    r = verify("note", ["I10"], {"em_agree": False, "suggested_em": "99214"})
    assert r["standing"] == ["em 99214"] and not r["all_rejected"]
    assert verify("note", ["I10"], {"em_agree": True})["all_rejected"] is False


# --- in the flow ---------------------------------------------------------------------------------------------------
from test_calibrated_gate import _autonomous_with_threshold, _workspace, pipe  # noqa: E402,F401


def _objecting(note, codes, em, settings):
    return {"agree": False, "confidence": 0.9, "em_agree": True, "suggested_em": em, "missing_codes": ["I10"],
            "unsupported_codes": [], "rationale": "fake", "provider": "fake", "model": "fake"}


def test_flow_records_the_check_and_by_default_still_sends_to_review(pipe, tmp_path, monkeypatch):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    _autonomous_with_threshold(ws)
    monkeypatch.setattr(llm_mod, "review_codes", _objecting)
    import codingict.intelligence.verifier as ver
    monkeypatch.setattr(ver, "verify", lambda *a: {"objections": [{"objection": "missing", "code": "I10",
                        "outcome": "rejected", "rule": "V2", "reason": "uncertain", "quote": ""}],
                        "all_rejected": True, "standing": []})
    monkeypatch.delenv("CODINGICT_LLM_OBJECTIONS", raising=False)
    out = ws.submit(encs[0].text, "autonomous-coding")
    assert out["status"] == "pending_review"
    assert out["result"]["llm"]["verification"]["all_rejected"] is True
    assert any("Independent check (V2)" in r for r in out["result"]["reasons"])

    monkeypatch.setenv("CODINGICT_LLM_OBJECTIONS", "verified")
    out2 = ws.submit(encs[0].text, "autonomous-coding")
    assert out2["status"] == "finalized" and out2["result"]["llm"]["agree_after_verification"] is True
    assert any("set aside by rule V2" in w for w in out2["result"]["watch"])

    monkeypatch.setattr(ver, "verify", lambda *a: {"objections": [], "all_rejected": False, "standing": ["missing I10"]})
    assert ws.submit(encs[0].text, "autonomous-coding")["status"] == "pending_review"


def test_free_text_objections_are_never_decided_by_a_rule():
    """Seen live: the model put sentences in its code lists. Such an item stays with a coder, never 'rejected'."""
    llm = {"unsupported_codes": ["Z79.4 IS NOT ALLOWED FOR TYPE 2 DIABETES"],
           "missing_codes": ["I12.9 IS NOT NEEDED BUT E11.22 IS A MORE SPECIFIC CODE"], "em_agree": True}
    r = verify(CASES["auto-endocrine"], ["E11.29", "Z79.4"], llm, "2026-12-01")
    assert {o["outcome"] for o in r["objections"]} == {"unresolved"} and not r["all_rejected"]
    assert len(r["standing"]) == 2


def test_code_with_its_title_is_read_as_that_code_but_hedged_or_double_items_are_not():
    from codingict.intelligence.verifier import _one_code
    assert _one_code("I10: ESSENTIAL (PRIMARY) HYPERTENSION") == "I10"
    assert _one_code("i10 - essential hypertension") == "I10"
    assert _one_code("E11.22: TYPE 2 DIABETES MORE SPECIFIC THAN E11.21") is None       # two codes
    assert _one_code("E78.00 SHOULD BE MORE SPECIFIC, CONSIDER E78.5") is None          # two codes, hedged
    assert _one_code("Z79.4 IS NOT ALLOWED FOR TYPE 2 DIABETES") is None                # meaning-changing words


def test_v5_rejects_a_condition_the_note_never_mentions_and_v2_reads_titled_items():
    """Both seen live: I13.2 suggested for a note with no heart failure; 'I10: ESSENTIAL ...' for 'probable high BP'."""
    r = verify(CASES["auto-endocrine"], ["E11.29", "N18.31"], {"missing_codes": ["I13.2"], "em_agree": True})
    assert _by_code(r)["I13.2"]["rule"] == "V5" and r["all_rejected"]
    r2 = verify(CASES["bill-estimate"], ["E11.21", "E78.00"],
                {"missing_codes": ["I10: ESSENTIAL (PRIMARY) HYPERTENSION"], "em_agree": True})
    assert _by_code(r2)["I10"]["rule"] == "V2" and r2["all_rejected"]
    hf = "ASSESSMENT: hypertension with chronic kidney disease stage 3; chronic heart failure, stable."
    assert _by_code(verify(hf, ["I12.9"], {"missing_codes": ["I13.0"], "em_agree": True}))["I13.0"]["outcome"] == "unresolved"


def test_v6_rejects_unsupported_objections_to_codes_documented_as_written():
    """Seen live: the model marked E11.29, I20.0 and E78.00 unsupported while the notes state them word for word."""
    r = verify(CASES["auto-endocrine"], ["E11.29", "Z79.4"],
               {"unsupported_codes": ["E11.29", "Z79.4"], "missing_codes": ["E11.22"], "em_agree": True})
    assert {o["code"]: o["rule"] for o in r["objections"]} == {"E11.29": "V6", "Z79.4": "V3", "E11.22": "V4"}
    assert r["all_rejected"]
    r = verify(CASES["bill-estimate"], ["E11.21", "E78.00"],
               {"unsupported_codes": ["E78.00"], "missing_codes": ["I10"], "em_agree": True})
    assert _by_code(r)["E78.00"]["rule"] == "V6" and r["all_rejected"]
    card = verify(CASES["auto-cardiology"], ["I20.0", "I50.42"],
                  {"unsupported_codes": ["I20.0", "I50.42"], "missing_codes": ["I11.0"], "em_agree": True})
    o = _by_code(card)
    assert o["I20.0"]["rule"] == "V6"
    # Until 20 Dec this stayed with a coder, and this test said "only 'heart failure' is written". The note does
    # write it: "chronic combined systolic and diastolic heart failure". The title only reads differently because it
    # carries the code set's optional words: "Chronic combined systolic (congestive) and diastolic (congestive) ...".
    assert o["I50.42"]["rule"] == "V6" and o["I50.42"]["quote"] == "chronic combined systolic and diastolic heart failure"
    assert o["I11.0"]["rule"] == "V5"                    # hypertensive heart disease, but no hypertension in the note
    assert card["all_rejected"]


def test_v6_reads_a_title_by_the_code_sets_own_conventions():
    """ICD-10-CM Official Guidelines, Section I.A.7: square brackets enclose synonyms and alternative wording, and
    parentheses enclose words that may be present or absent without affecting the code. Seen live on 20 Dec: the
    model called R94.31 unsupported on a note that says "Abnormal electrocardiogram"."""
    card = verify(CASES["auto-cardiology"], ["I20.0", "I50.42", "R94.31"],
                  {"unsupported_codes": ["I20.0", "R94.31"], "missing_codes": [], "em_agree": True})
    o = _by_code(card)
    assert o["R94.31"]["rule"] == "V6" and o["R94.31"]["quote"].lower() == "abnormal electrocardiogram"
    assert "abnormal electrocardiogram [ecg] [ekg]" in o["R94.31"]["reason"]              # the title is cited as printed
    assert card["all_rejected"] and card["standing"] == []

    def settled(code: str, note: str) -> str:
        r = verify(note, [code], {"unsupported_codes": [code], "em_agree": True})
        return _by_code(r)[code]["quote"] if _by_code(r)[code]["outcome"] == "rejected" else ""

    # The optional words may be left out, or written with or without their brackets.
    assert settled("I10", "ASSESSMENT: essential hypertension, stable.") == "essential hypertension"
    assert settled("I10", "ASSESSMENT: Essential (primary) hypertension.") == "Essential (primary) hypertension"
    assert settled("I10", "ASSESSMENT: essential primary hypertension.") == "essential primary hypertension"
    assert settled("I50.22", "ASSESSMENT: chronic systolic\nheart failure.") == "chronic systolic heart failure"
    assert settled("G47.33", "ASSESSMENT: obstructive sleep apnea, on CPAP.") == "obstructive sleep apnea"
    assert settled("J44.1", "ASSESSMENT: chronic obstructive pulmonary disease with exacerbation.")
    assert settled("J44.1", "ASSESSMENT: chronic obstructive pulmonary disease with acute exacerbation.")
    assert settled("B20", "ASSESSMENT: human immunodeficiency virus (HIV) disease.")
    assert settled("N18.2", "ASSESSMENT: chronic kidney disease, stage 2.") and settled("N18.2", "ASSESSMENT: chronic kidney disease, stage 2 (mild).")
    assert settled("J45.901", "ASSESSMENT: asthma with acute exacerbation.")                  # "unspecified" is still dropped
    # Every other word of the title must be there. A synonym in place of a word is for a coder.
    assert settled("I10", "ASSESSMENT: hypertension, stable.") == ""
    assert settled("R94.31", "ASSESSMENT: abnormal ECG.") == ""
    assert settled("I50.22", "ASSESSMENT: chronic diastolic heart failure.") == ""
    assert settled("J44.1", "ASSESSMENT: chronic obstructive pulmonary disease, stable.") == ""
    assert settled("N18.2", "ASSESSMENT: chronic kidney disease, stage 3.") == ""
    # The words must stand as words, and one word alone is too little to go by, as before.
    assert settled("I20.0", "ASSESSMENT: unstable anginal pain.") == ""
    assert settled("E66.9", "ASSESSMENT: obesity.") == ""                                   # "Obesity, unspecified"
    assert settled("F41.0", "ASSESSMENT: panic disorder.") == "panic disorder"             # two words that must be there
    # Parentheses that are part of a word are not optional words: the title must be met as it is printed.
    assert settled("E78.41", "ASSESSMENT: elevated lipoprotein(a).") == "elevated lipoprotein(a)"
    assert settled("E78.41", "ASSESSMENT: elevated lipoprotein.") == ""
    assert settled("M15.0", "ASSESSMENT: primary generalized osteoarthritis.") == ""


def test_every_title_in_the_catalogue_is_met_when_written_as_printed():
    """Whatever brackets and parentheses a title has, a note that writes it exactly as the code set prints it states
    it. Also a guard for titles added to the catalogue later."""
    import re

    from codingict.codes import ICD10
    from codingict.intelligence.verifier import _title_pattern
    for code, entry in ICD10.items():
        printed = re.sub(r",?\s*unspecified\b", "", entry.title.lower()).strip(" ,")
        pattern, needed = _title_pattern(printed)
        assert needed <= len(printed.split()), code
        if needed >= 2:
            assert re.search(r"(?<!\w)" + pattern + r"(?!\w)", f"ASSESSMENT: {printed} - stable.", re.I), (code, entry.title)


def test_v6_does_not_count_a_titles_optional_words_towards_the_two_it_needs(monkeypatch):
    """One word is too little to go by. A title of one word and an optional one is still one word."""
    from types import SimpleNamespace

    from codingict.intelligence import verifier
    monkeypatch.setitem(verifier.ICD10, "Q99.99", SimpleNamespace(title="Polyuria (nocturnal)"))
    for note in ("ASSESSMENT: polyuria.", "ASSESSMENT: polyuria (nocturnal)."):
        r = verify(note, ["Q99.99"], {"unsupported_codes": ["Q99.99"], "em_agree": True})
        assert _by_code(r)["Q99.99"]["outcome"] == "unresolved", note


@pytest.mark.parametrize("code, note", [
    ("R06.02", "HPI: He reports continued dyspnea. Denies shortness of breath, cough."),
    ("I10", "FAMILY HISTORY: Mother with essential hypertension."),
    ("I10", "ASSESSMENT: probable essential hypertension; recheck in two weeks."),
    ("I20.0", "PAST MEDICAL HISTORY: history of unstable angina."),
    ("G47.33", "HPI: No obstructive sleep apnea."),
    ("R94.31", "FAMILY HISTORY:\nAbnormal electrocardiogram in a brother."),
])
def test_v6_is_not_met_by_words_that_are_denied_uncertain_history_or_about_the_family(code, note):
    r = verify(note, [code], {"unsupported_codes": [code], "em_agree": True})
    assert _by_code(r)[code]["outcome"] == "unresolved" and r["standing"] == [f"unsupported {code}"]


def test_v6_quotes_the_statement_that_stands_and_a_titles_own_words_are_not_a_denial():
    # Written once as denied and once as a finding: the finding is what settles it, and what is quoted.
    note = "HPI: Denies shortness of breath at rest.\nASSESSMENT: 1. Shortness of breath on exertion, worsening."
    o = _by_code(verify(note, ["R06.02"], {"unsupported_codes": ["R06.02"], "em_agree": True}))["R06.02"]
    assert o["rule"] == "V6" and o["quote"] == "Shortness of breath"
    # "without" and "not" inside a title are the code's own words, not a denial of it.
    for code, said in (("B02.9", "Zoster without complications"), ("J40", "Bronchitis, not specified as acute or chronic")):
        o = _by_code(verify(f"ASSESSMENT: 1. {said} - improving.", [code], {"unsupported_codes": [code], "em_agree": True}))[code]
        assert o["rule"] == "V6" and o["quote"] == said, code
    # The distinctive part of a combination code is held to the same: denied, it settles nothing.
    assert _by_code(verify("ASSESSMENT: no other diabetic kidney complication.", ["E11.29"],
                           {"unsupported_codes": ["E11.29"], "em_agree": True}))["E11.29"]["outcome"] == "unresolved"


def test_v6_needs_the_code_to_be_on_the_claim():
    r = verify("ASSESSMENT: unstable angina.", ["I10"], {"unsupported_codes": ["I20.0"], "em_agree": True})
    assert _by_code(r)["I20.0"]["outcome"] == "unresolved"
