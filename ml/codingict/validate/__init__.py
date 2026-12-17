"""Validation harness: leakage-safe splits, evidence checks, risk-coverage curves and adjudicated labels."""
from .adjudication import load as load_adjudicated
from .evidence_check import (
    FINDING_SCHEMA,
    FINDING_STATUSES,
    check_code,
    check_finding,
    check_findings,
    finding_from_span,
    normalize_finding,
    score_set,
    score_spans,
    validate_finding,
)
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
    "FINDING_SCHEMA", "FINDING_STATUSES", "FrozenSplitError", "LeakageError", "Split", "assert_no_leak",
    "by_cohort", "check_code", "check_finding", "check_findings", "check_no_patient_overlap", "curve",
    "finding_from_span", "freeze", "guard_path", "is_frozen", "leaks", "load_adjudicated", "normalize_finding",
    "score_set", "score_spans", "split", "validate_finding",
]
