"""Expanded outpatient catalog: code validity, synthetic-data coverage and guideline consistency."""

from collections import Counter

import pytest

from codingict import refdata
from codingict.codes import ICD10, bmi_code
from codingict.edits import evaluate
from codingict.rules import apply_guidelines
from codingict.synth import (
    CONCEPT_LABELS, CONCEPTS, EXCLUSIVE_GROUPS, SPECIALTIES, STATUS_CONCEPTS, generate,
)


def test_catalog_has_the_target_number_of_codes():
    assert 280 <= len(ICD10) <= 320


def test_catalog_codes_are_valid_billable_icd10cm_codes():
    _, codes = refdata.icd10cm()
    if not codes:
        pytest.skip("reference ICD-10-CM files not fetched")
    missing = [c for c in ICD10 if c not in codes]
    assert not missing
    assert not [c for c in ICD10 if not codes[c]["billable"]]
    for c, entry in ICD10.items():
        assert entry.title and entry.category


def test_concepts_and_specialties_cover_the_catalog():
    assert set(CONCEPTS) <= set(ICD10)
    assert STATUS_CONCEPTS <= set(ICD10)
    assert set(CONCEPT_LABELS) == set(CONCEPTS) | STATUS_CONCEPTS
    pool = {c for codes in SPECIALTIES.values() for c in codes}
    assert not (set(CONCEPTS) - pool)
    for name, codes in SPECIALTIES.items():
        assert len(codes) == len(set(codes)), f"duplicate code within {name}"
    assert pool <= set(ICD10)
    mentions = Counter(m for c in CONCEPTS.values() for m in c.mentions)
    assert not [m for m, n in mentions.items() if n > 1]
    for c in CONCEPTS.values():
        assert c.mentions and all(m.strip() for m in c.mentions)
        assert c.kind in {"chronic", "acute"}
    for group in EXCLUSIVE_GROUPS:
        assert group <= set(CONCEPTS)


def test_bmi_code_adult_bands_match_the_catalog():
    assert bmi_code(29.9) is None
    assert bmi_code(30.0) == "Z68.30"
    assert bmi_code(39.9) == "Z68.39"
    assert bmi_code(40.0) == "Z68.41"
    assert bmi_code(44.9) == "Z68.41"
    assert bmi_code(45.0) is None
    for v in (30.0, 34.5, 39.9, 40.0, 44.9):
        assert bmi_code(v) in ICD10


def test_generator_uses_the_expanded_catalog_consistently():
    encs = generate(300, seed=11)
    assert [e.text for e in encs] == [e.text for e in generate(300, seed=11)]
    seen = Counter()
    for e in encs:
        assert set(e.concepts) <= set(CONCEPT_LABELS)
        for code in e.codes:
            assert code in ICD10, code
            seen[code] += 1
        for group in EXCLUSIVE_GROUPS:
            if group & set(e.concepts) == {"E10.9", "E11.9"}:
                continue  # deliberate Endocrinology documentation conflict for Excludes1
            assert len(group & set(e.concepts)) <= 1
    assert len(seen) >= 100  # the wider pools actually get exercised


def test_rules_cover_the_new_code_families():
    res = apply_guidelines({"I10", "I50.22"})
    assert set(res.codes) == {"I11.0", "I50.22"}

    res = apply_guidelines({"E11.40", "Z79.4", "Z79.84"})
    assert set(res.codes) == {"E11.40", "Z79.4", "Z79.84"}

    res = apply_guidelines({"E10.65", "Z79.4"})
    assert set(res.codes) == {"E10.65"}

    res = apply_guidelines({"E11.9", "R73.9"})
    assert set(res.codes) == {"E11.9"}

    res = apply_guidelines({"E11.21", "N18.31"})
    assert set(res.codes) == {"E11.21", "N18.31"}

    assert set(apply_guidelines({"E66.01"}, bmi=42.0).codes) == {"E66.01", "Z68.41"}
    assert set(apply_guidelines({"E66.3"}, bmi=27.5).codes) == {"E66.3"}
    assert set(apply_guidelines({"J18.9", "R05.9"}).codes) == {"J18.9"}
    assert set(apply_guidelines({"M19.011", "M25.511"}).codes) == {"M19.011"}
    assert set(apply_guidelines({"M19.012", "M25.511"}).codes) == {"M19.012", "M25.511"}
    assert apply_guidelines({"M16.10"}).flags


def test_claim_edits_cover_the_new_code_families():
    def ids(codes, em=None, text="", dos="2027-02-01", payer=None):
        return {f["edit"] for f in evaluate(codes, em, text, payer=payer, dos=dos)["findings"]}

    assert "C04" in ids(["E10.65", "E11.40"])
    assert "C04" in ids(["R73.9", "E11.21"])
    assert "C04" in ids(["M16.0", "M16.11"])
    assert "C06" in ids(["M16.10"], text="Primary osteoarthritis of the right hip")
    assert "C08" in ids(["Z68.41"], text="15-year-old male")
    assert "C05" in ids(["J01.90", "R05.9"])
    assert "C05" in ids(["M19.011", "M25.511"])
    assert "A01" in ids(["Z68.41"], payer="demo-payer-a")
    assert "A01" not in ids(["Z68.41", "E66.01"], payer="demo-payer-a")
