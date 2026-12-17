from codingict.mdm import Problem, assign_em, mdm_level
from codingict.synth import CONCEPT_LABELS, generate
from codingict.text import tokenize


def test_mdm_two_of_three():
    m = mdm_level([Problem("chronic", "worsening")], n_data_items=0, independent_historian=False,
                  rx=True, otc=False, hospital=False)
    assert m["level"] == "moderate"  # problems moderate + risk moderate
    m = mdm_level([Problem("acute", "acute")], 0, False, rx=False, otc=True, hospital=False)
    assert m["level"] == "low"


def test_not_worsening_is_stable():
    note = ("VISIT TYPE: Established patient office visit\n"
            "DATA: Reviewed prior labs. Reviewed medication list.\nASSESSMENT AND PLAN:\n"
            "1. Hypertension - not worsening. Continue lisinopril.")
    em, mdm = assign_em(note)
    assert mdm["detail"]["problems_addressed"] == ["1. Hypertension -> stable"]
    assert mdm["detail"]["prescription_management"] is False
    assert em == "99213"


def test_uncertain_diagnosis_not_a_problem():
    note = ("VISIT TYPE: New patient office visit\nASSESSMENT AND PLAN:\n"
            "1. Chest pain - acute, uncomplicated. Monitor.\n2. Rule out CAD; workup as above.")
    _, mdm = assign_em(note)
    assert len(mdm["detail"]["problems_addressed"]) == 1


def test_preventive_visit_has_no_office_em():
    em, _ = assign_em("VISIT TYPE: Annual preventive exam\nASSESSMENT AND PLAN:\n1. Annual preventive examination completed.")
    assert em is None


def test_generator_is_deterministic_and_labels_valid():
    a, b = generate(50, seed=1), generate(50, seed=1)
    assert [e.text for e in a] == [e.text for e in b]
    for e in a:
        assert set(e.concepts) <= set(CONCEPT_LABELS)
        assert "ASSESSMENT AND PLAN:" in e.text


def test_tokenizer_keeps_clinical_tokens():
    toks = [t for t, _, _ in tokenize("CKD 3b, BMI 31.4, a-fib")]
    assert "3b" in toks and "31.4" in toks and "a-fib" in toks
