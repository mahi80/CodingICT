"""M11 scoring script: refuses inputs that don't match the pre-registration; endpoints and intervals are right."""
from __future__ import annotations

import json

import pytest

from codingict.validate import study


def _write(tmp_path, gold, pred, **pre):
    g = tmp_path / "gold.jsonl"
    g.write_text("\n".join(json.dumps(r) for r in gold))
    p = tmp_path / "pred.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in pred))
    reg = {"study_id": "S1", "registered_on": "2027-01-01", "predictions_frozen_on": "2027-01-05",
           "frozen_split_sha256": study.sha256(g), "model_fingerprint": "abc", "data_source": "synthetic",
           "primary_bar": {"claim_exact_match": 0.8, "on": "lower_95"}, "selective_risk_ceiling": 0.05,
           "min_per_specialty": 10, "specialties": ["cardiology", "dermatology"]} | pre
    r = tmp_path / "prereg.json"
    r.write_text(json.dumps(reg))
    return r, g, p


def _case(i, spec, right=True, auto=True):
    gold = {"encounter_id": f"e{i}", "specialty": spec, "coder1_codes": "I10;E11.9", "coder2_codes": "I10;E11.9",
            "adjudicated_codes": "I10;E11.9", "adjudicated_em": "99213", "synthetic": True}
    pred = {"encounter_id": f"e{i}", "codes": ["I10", "E11.9"] if right else ["I10"], "em": "99213",
            "automated": auto, "model_fingerprint": "abc"}
    return gold, pred


def _set(n_right, n_wrong, spec="cardiology"):
    cases = [_case(i, spec) for i in range(n_right)] + [_case(n_right + i, spec, right=False, auto=False)
                                                        for i in range(n_wrong)]
    return [c[0] for c in cases], [c[1] for c in cases]


def test_endpoints_and_intervals(tmp_path):
    gold, pred = _set(18, 2)
    r = study.score(*_write(tmp_path, gold, pred))
    card = r["specialties"]["cardiology"]
    assert card["claim_exact_match"]["rate"] == 0.9 and card["claim_exact_match"]["ci95"] == study.wilson(18, 20)
    assert card["automation_rate"]["k"] == 18 and card["false_accept_rate"]["k"] == 0
    assert card["codes"]["precision"] == 1.0 and card["codes"]["recall"] == round(38 / 40, 4)
    assert card["meets_primary_bar"] is False  # 90% point estimate, but the lower bound is below 80%
    assert r["specialties"]["dermatology"]["reportable"] is False
    assert r["counts_as_validation"] is False and "never validation" in r["note"]
    assert r["inter_coder"]["claim_exact_match"]["rate"] == 1.0


def test_wilson_matches_known_values():
    assert study.wilson(0, 10)[0] == 0.0
    lo, hi = study.wilson(90, 100)
    assert 0.82 < lo < 0.83 and 0.94 < hi < 0.95


def test_kappa():
    assert study.kappa([True, False] * 5, [True, False] * 5) == 1.0
    assert study.kappa([True, True, False, False], [True, False, True, False]) == 0.0


@pytest.mark.parametrize("change, message", [
    ({"frozen_split_sha256": "0" * 64}, "frozen split"),
    ({"model_fingerprint": "other"}, "fingerprint"),
    ({"registered_on": "2027-02-01"}, "dated after"),
])
def test_refuses_mismatched_inputs(tmp_path, change, message):
    gold, pred = _set(5, 0)
    paths = _write(tmp_path, gold, pred, **change)
    with pytest.raises(study.StudyError, match=message):
        study.score(*paths)


def test_refuses_missing_predictions_and_unexplained_disagreement(tmp_path):
    gold, pred = _set(5, 0)
    with pytest.raises(study.StudyError, match="1 missing"):
        study.score(*_write(tmp_path, gold, pred[:-1]))
    gold[0] = gold[0] | {"coder2_codes": "I10"}
    with pytest.raises(study.StudyError, match="disagreement_reason"):
        study.score(*_write(tmp_path, gold, pred))


def test_cli(tmp_path, capsys):
    gold, pred = _set(5, 0)
    reg, g, p = _write(tmp_path, gold, pred)
    assert study.main(["--prereg", str(reg), "--gold", str(g), "--pred", str(p)]) == 0
    assert json.loads(capsys.readouterr().out)["study_id"] == "S1"
    reg.write_text(json.dumps(json.loads(reg.read_text()) | {"model_fingerprint": "zzz"}))
    assert study.main(["--prereg", str(reg), "--gold", str(g), "--pred", str(p)]) == 2
