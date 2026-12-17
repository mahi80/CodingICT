"""Validation harness: leakage-safe splits, evidence checks, risk-coverage curves and adjudicated labels."""
from .adjudication import load as load_adjudicated
from .evidence_check import check_code, score_set, score_spans
from .riskcov import by_cohort, curve
from .splits import (
    FrozenSplitError,
    LeakageError,
    Split,
    assert_no_leak,
    check_no_patient_overlap,
    freeze,
    guard_path,
    is_frozen,
    leaks,
    split,
)

__all__ = [
    "FrozenSplitError", "LeakageError", "Split", "assert_no_leak", "by_cohort",
    "check_code", "check_no_patient_overlap", "curve", "freeze", "guard_path",
    "is_frozen", "leaks", "load_adjudicated", "score_set", "score_spans", "split",
]
