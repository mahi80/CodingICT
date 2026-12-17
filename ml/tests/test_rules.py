from codingict.rules import apply_guidelines, extract_facts


def codes(*concepts, **kw):
    return set(apply_guidelines(set(concepts), **kw).codes)


def test_hypertension_with_ckd_uses_combination_code():
    assert codes("I10", "N18.31") == {"I12.9", "N18.31"}


def test_hypertension_with_heart_failure():
    assert codes("I10", "I50.9") == {"I11.0", "I50.9"}


def test_hypertension_heart_failure_and_ckd():
    assert codes("I10", "I50.9", "N18.4") == {"I13.0", "I50.9", "N18.4"}


def test_type2_diabetes_with_ckd_replaces_uncomplicated_code():
    assert codes("E11.9", "N18.32", "Z79.84") == {"E11.22", "N18.32", "Z79.84"}


def test_hyperglycemia_kept_alongside_ckd_complication():
    assert codes("E11.65", "N18.30") == {"E11.22", "E11.65", "N18.30"}


def test_no_long_term_insulin_code_for_type1():
    assert codes("E10.9", "Z79.4") == {"E10.9"}


def test_insulin_without_diabetes_is_flagged():
    r = apply_guidelines({"Z79.4", "I10"})
    assert "Z79.4" not in r.codes and r.flags


def test_bmi_needs_weight_diagnosis():
    assert codes("E66.9", bmi=33.4) == {"E66.9", "Z68.33"}
    assert codes("I10", bmi=33.4) == {"I10"}


def test_integral_symptoms_dropped():
    assert codes("J44.9", "R05.9") == {"J44.9"}
    assert codes("M17.11", "M25.561") == {"M17.11"}
    assert codes("M17.12", "M25.561") == {"M17.12", "M25.561"}  # different side: not integral


def test_prediabetes_excludes1_with_diabetes():
    assert codes("R73.03", "E11.9") == {"E11.9"}


def test_type1_type2_conflict_flags_review():
    r = apply_guidelines({"E10.9", "E11.9"})
    assert any("Excludes1" in f for f in r.flags)


def test_unspecified_laterality_flags_query():
    assert apply_guidelines({"M17.10"}).flags


def test_preventive_exam_abnormal_findings():
    assert codes("Z00.00", "E78.5", abnormal_findings=True) == {"Z00.01", "E78.5"}
    assert codes("Z00.00", abnormal_findings=False) == {"Z00.00"}


def test_specific_depression_supersedes_unspecified():
    assert codes("F32.A", "F33.1") == {"F33.1"}


def test_extract_facts():
    f = extract_facts("VITALS: BP 120/80, BMI 31.2\nNo abnormal findings on today's exam.")
    assert f == {"bmi": 31.2, "abnormal_findings": False}
