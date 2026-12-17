import inspect
import json
from types import SimpleNamespace

import pytest

from codingict.validate import (
    FrozenSplitError,
    LeakageError,
    curve,
    freeze,
    guard_path,
    load_adjudicated,
    score_spans,
    split,
)


def _enc(i, patient, site="s1", time="2026-01"):
    e = SimpleNamespace(id=f"e{i}", text="x" * 30, patient=patient, site=site, time=time)
    return e


def test_A1_split_keeps_patients_together_and_refuses_leakage():
    encs = [_enc(i, f"p{i % 6}", site=f"s{i % 2}", time=f"2026-{(i % 3) + 1:02d}") for i in range(48)]
    sp = split(encs, by=("patient", "site", "time"), dev_frac=0.2, test_frac=0.2, seed=3)
    assert len(sp.train) + len(sp.dev) + len(sp.test) == 48
    assert sp.train and sp.dev and sp.test
    assert {e.patient for e in sp.train}.isdisjoint({e.patient for e in sp.dev})
    assert {e.patient for e in sp.train}.isdisjoint({e.patient for e in sp.test})
    assert {e.patient for e in sp.dev}.isdisjoint({e.patient for e in sp.test})

    # With the patient dimension, one patient at two sites still stays together.
    same = [_enc(0, "shared", site="a"), _enc(1, "shared", site="b"), _enc(2, "other", site="a")]
    sp2 = split(same, by=("patient", "site"), test_frac=0.5, dev_frac=0.0, seed=0)
    where = {e.id: name for name, g in (("train", sp2.train), ("dev", sp2.dev), ("test", sp2.test)) for e in g}
    assert where["e0"] == where["e1"]

    # A site-only grouping that places the same patient on both sides is refused.
    with pytest.raises(LeakageError):
        split(same, by=("site",), test_frac=0.5, dev_frac=0.0, seed=0)


def test_A2_family_member_span_is_unsupported():
    text = "HPI: Patient here for follow-up.\nFAMILY HISTORY: mother has type 2 diabetes mellitus."
    start = text.index("type 2 diabetes mellitus")
    end = start + len("type 2 diabetes mellitus")
    enc = {"text": text, "result": {"codes": [
        {"code": "E11.9", "evidence": [{"start": start, "end": end, "text": "type 2 diabetes mellitus"}]},
        {"code": "I10", "evidence": []},
    ]}}
    verdicts = {v["code"]: v for v in score_spans(enc, ["E11.9", "I10"])}
    assert verdicts["E11.9"]["verdict"] == "unsupported"
    assert verdicts["E11.9"]["status"] == "family"
    assert verdicts["I10"]["verdict"] == "unsupported" and verdicts["I10"]["status"] == "missing"
    # An affirmed patient span is supported.
    text2 = "ASSESSMENT: Essential hypertension, stable."
    a = text2.index("Essential hypertension")
    enc2 = {"text": text2, "codes": [{"code": "I10", "evidence": [
        {"start": a, "end": a + len("Essential hypertension"), "text": "Essential hypertension"}]}]}
    assert score_spans(enc2, enc2["codes"])[0]["verdict"] == "supported"


def test_A3_risk_coverage_curve_matches_hand_table():
    rows = [
        {"score": 0.9, "correct": True, "specialty": "ortho", "payer": "cash"},
        {"score": 0.8, "correct": False, "specialty": "ortho", "payer": "cash"},
        {"score": 0.4, "correct": True, "specialty": "ortho", "payer": "cash"},
        {"score": 0.2, "correct": False, "specialty": "ortho", "payer": "cash"},
        {"score": 0.7, "correct": True, "specialty": "primary", "payer": "insurance"},
        {"score": 0.6, "correct": True, "specialty": "primary", "payer": "insurance"},
    ]
    table = curve(rows, by="specialty", thresholds=(0.5, 0.9))
    ortho = {r["threshold"]: r for r in table if r["group"]["specialty"] == "ortho"}
    assert ortho[0.5]["auto"] == 2 and ortho[0.5]["coverage"] == 0.5
    assert ortho[0.5]["selective_risk"] == 0.5 and ortho[0.5]["errors"] == 1
    assert ortho[0.5]["ci95"][0] < 0.2 and ortho[0.5]["ci95"][1] > 0.8
    assert ortho[0.9]["auto"] == 1 and ortho[0.9]["selective_risk"] == 0.0
    primary = {r["threshold"]: r for r in table if r["group"]["specialty"] == "primary"}
    assert primary[0.5]["auto"] == 2 and primary[0.5]["selective_risk"] == 0.0

    both = curve(rows, by=("specialty", "payer"), thresholds=(0.5,))
    assert len(both) == 2
    assert {tuple(r["group"].items()) for r in both} == {
        (("specialty", "ortho"), ("payer", "cash")),
        (("specialty", "primary"), ("payer", "insurance")),
    }


def test_A4_frozen_test_split_guard_and_static_training_check(tmp_path):
    test_file = tmp_path / "test.jsonl"
    test_file.write_text('{"text": "x"}\n')
    assert guard_path(test_file) == test_file
    freeze(test_file)
    with pytest.raises(FrozenSplitError):
        guard_path(test_file)

    from codingict import train
    src = inspect.getsource(train._train)
    # Training builds splits in memory and only writes the test file; it never loads it back for fitting.
    assert "load_jsonl" not in src and "read_text" not in src


def test_adjudication_import_keeps_reasons_and_rejects_missing_reason(tmp_path):
    p = tmp_path / "adj.jsonl"
    rows = [
        {"id": "a1", "text": "Established patient follow-up for hypertension." * 2,
         "coder1_codes": ["I10"], "coder2_codes": ["I10"], "final_em": "99213"},
        {"id": "a2", "text": "Established patient follow-up for diabetes and hypertension." * 2,
         "coder1_codes": "E11.9;I10", "coder2_codes": "E11.9", "adjudicated_codes": "E11.9;I10",
         "disagreement_reason": "I10 documented in assessment", "patient": "p1", "site": "s1", "em": "99214"},
    ]
    p.write_text("\n".join(json.dumps(r) for r in rows))
    encs = load_adjudicated(p)
    assert len(encs) == 2 and encs[0].codes == ["I10"] and encs[0].em == "99213"
    adj = encs[1].facts["adjudication"]
    assert adj["disagreed"] is True and adj["disagreement_reason"] == "I10 documented in assessment"
    assert encs[1].patient == "p1" and encs[1].site == "s1"

    bad = tmp_path / "bad.jsonl"
    bad.write_text(json.dumps({"text": "Established patient follow-up for diabetes." * 2,
                               "coder1_codes": "E11.9", "coder2_codes": "E11.65",
                               "adjudicated_codes": "E11.9"}))
    with pytest.raises(ValueError, match="disagreement_reason"):
        load_adjudicated(bad)
