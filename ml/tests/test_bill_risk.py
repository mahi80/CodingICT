from pathlib import Path

from codingict.bill import parse_bill

ROOT = Path(__file__).resolve().parents[2]
HEAD = "SYNTHETIC DEMO DATA - not a real patient\nDate of Admission: 10/11/2026\nDate of Discharge: 12/11/2026\n"


def _codes(text):
    return {r["code"] for r in parse_bill(text)["risk"]}


def test_shipped_demo_bills_raise_no_review_indicators():
    for i in range(1, 6):
        risk = parse_bill((ROOT / f"data/demo/bills/bill_{i}.txt").read_text())["risk"]
        assert not [r for r in risk if r["level"] == "review"], (i, risk)


def test_high_pharmacy_share_and_icu_without_icu_diagnosis():
    t = HEAD + "Diagnosis: acute gastroenteritis A09\nICU charges (2 days) 30,000.00\nPharmacy 40,000.00\nConsultation 5,000.00\nGrand Total 75,000.00\n"
    c = _codes(t)
    assert {"pharmacy_share", "icu_without_icu_diagnosis"} <= c
    r = next(x for x in parse_bill(t)["risk"] if x["code"] == "pharmacy_share")
    assert r["rule_out_first"] and "not" not in r["level"]


def test_icu_with_an_icu_diagnosis_is_not_flagged_and_same_day_surgery_is():
    t = HEAD + "Diagnosis: sepsis with septic shock R65.21\nICU charges (2 days) 30,000.00\nConsultation 5,000.00\nGrand Total 35,000.00\n"
    assert "icu_without_icu_diagnosis" not in _codes(t)
    same = HEAD.replace("12/11/2026", "10/11/2026") + "Surgeon Fees 18,000.00\nGrand Total 18,000.00\n"
    assert "same_day_surgery" in _codes(same)


def test_indicators_are_worded_as_prompts_not_accusations():
    t = HEAD + "ICU charges (2 days) 30,000.00\nPharmacy 40,000.00\nGrand Total 70,000.00\n"
    for r in parse_bill(t)["risk"]:
        assert "fraud" not in (r["what"] + r["why"]).lower() and r["rule_out_first"]
