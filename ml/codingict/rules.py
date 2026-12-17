"""Symbolic coding-guideline engine.

The neural model reads the note and reports *clinical concepts* (what the
provider documented as active today). This module turns those concepts into
claim-ready ICD-10-CM codes by applying ICD-10-CM Official Guidelines for
Coding and Reporting, and records every decision in an audit trail.

Rules implemented (guideline references are to the ICD-10-CM Official Guidelines):
  R1  Hypertension + CKD        -> I12.9 (presumed causal link, I.C.9.a.2)
  R2  Hypertension + HF         -> I11.0 (I.C.9.a.1), plus I50.9
  R3  Hypertension + HF + CKD   -> I13.0 (I.C.9.a.3)
  R4  Type 2 DM + CKD           -> E11.22 ("with" presumes the link, I.A.15)
  R5  Unspecified code dropped when a more specific code of the same family is present
  R6  Excludes1 conflicts (E10 vs E11, prediabetes vs diabetes)
  R7  Z79.4 is not assigned for type 1 diabetes (I.C.4.a.3)
  R8  Z79.4 / Z79.84 need a diabetes diagnosis
  R9  BMI (Z68) is reported only with an associated weight diagnosis (I.B.14)
  R10 Signs/symptoms integral to a confirmed diagnosis are not coded (I.B.5)
  R11 Unspecified laterality -> query the provider (I.B.13)
  R12 Preventive exam with abnormal findings -> Z00.01 (I.C.21.c.13)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .codes import ICD10, bmi_code

CKD = {"N18.1", "N18.2", "N18.30", "N18.31", "N18.32", "N18.4"}  # stages 1-4: HTN combination codes
CKD_ANY = CKD | {"N18.5", "N18.6", "N18.9"}
T2DM = {"E11.9", "E11.65"}  # uncomplicated/hyperglycemia: crosswalked to E11.22 with CKD
T2DM_CODES = T2DM | {"E11.21", "E11.29", "E11.40", "E11.42", "E11.319"}
T1DM = {"E10.9", "E10.65"}
OTHER_DM = {"E13.9", "E09.9"}
DIABETES = T2DM_CODES | T1DM | OTHER_DM | {"E11.22"}
HF = {"I50.9", "I50.22", "I50.32", "I50.42"}
RESP_DX = {
    "J00", "J01.00", "J01.90", "J02.9", "J03.90", "J04.0", "J06.9", "J12.9", "J18.9", "J20.9", "J22",
    "J30.9", "J31.0", "J32.9", "J35.01", "J40", "J42", "J43.9", "J44.0", "J44.1", "J44.9",
    "J45.20", "J45.30", "J45.40", "J45.50", "J45.901", "J45.909", "J47.9", "J84.10",
}
INTEGRAL = [
    ("M25.561", {"M17.11", "M17.0"}, "Right knee pain"),
    ("M25.562", {"M17.12", "M17.0"}, "Left knee pain"),
    ("M25.511", {"M19.011", "M75.41"}, "Right shoulder pain"),
    ("M25.512", {"M19.012", "M75.42"}, "Left shoulder pain"),
    ("M25.519", {"M75.40", "M75.100"}, "Shoulder pain"),
    ("M25.551", {"M16.11", "M16.0"}, "Right hip pain"),
    ("M25.552", {"M16.12", "M16.0"}, "Left hip pain"),
]


@dataclass
class RulesResult:
    codes: list[str]
    audit: list[dict] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)  # reasons a human must look


def _log(audit: list[dict], rule: str, action: str, detail: str) -> None:
    audit.append({"rule": rule, "action": action, "detail": detail})


RULE_IDS = {
    "R1-R3": "Hypertension combination codes (CKD / heart failure)",
    "R4": "Type 2 diabetes with CKD -> E11.22",
    "R5": "Drop unspecified code when a specific one is present",
    "R6": "Excludes1 conflicts",
    "R7": "No Z79.4 for type 1 diabetes",
    "R8": "Long-term drug status codes need a diabetes diagnosis",
    "R9": "BMI only with a weight diagnosis",
    "R10": "Drop symptoms integral to a confirmed diagnosis",
    "R11": "Unspecified laterality -> provider query",
    "R12": "Preventive exam with abnormal findings -> Z00.01",
}


def apply_guidelines(concepts: set[str] | list[str], bmi: float | None = None,
                     abnormal_findings: bool = False, enabled: set[str] | None = None) -> RulesResult:
    """Apply the rules in RULE_IDS (all of them when `enabled` is None)."""
    c = set(concepts)

    def on(rule: str) -> bool:
        return enabled is None or rule in enabled

    audit: list[dict] = []
    flags: list[str] = []

    def drop(code: str, rule: str, why: str) -> None:
        if code in c:
            c.discard(code)
            _log(audit, rule, f"removed {code}", why)

    def add(code: str, rule: str, why: str) -> None:
        if code not in c:
            c.add(code)
            _log(audit, rule, f"added {code}", why)

    has_ckd = bool(c & CKD)
    has_ckd_any = bool(c & CKD_ANY)
    has_hf = bool(c & HF)

    # R6 Excludes1 conflicts first, so later rules see a consistent picture.
    if on("R6") and (c & T1DM) and (c & (T2DM_CODES | OTHER_DM)):
        flags.append("Excludes1 conflict: type 1 and type 2 diabetes both documented - query provider")
        _log(audit, "R6", "flagged", "E10 and E11 are Excludes1 with each other")
    if on("R6") and "R73.03" in c and (c & DIABETES):
        drop("R73.03", "R6", "Prediabetes is Excludes1 with diabetes mellitus")
    if on("R6") and "R73.9" in c and (c & DIABETES):
        drop("R73.9", "R6", "Hyperglycemia, unspecified is not coded with a diabetes diagnosis")

    # R1-R3 hypertension combination codes
    if on("R1-R3") and "I10" in c and (has_ckd or has_hf):
        if has_ckd and has_hf:
            add("I13.0", "R3", "Hypertension with heart failure and CKD stage 1-4 uses combination code I13.0")
        elif has_hf:
            add("I11.0", "R2", "Hypertension with heart failure uses combination code I11.0; the HF code is kept to specify the type")
        else:
            add("I12.9", "R1", "Hypertension with CKD stage 1-4: causal relationship presumed")
        drop("I10", "R1-R3", "Replaced by hypertensive combination code")

    # R4 diabetes with CKD
    if on("R4") and c & T2DM and has_ckd_any:
        add("E11.22", "R4", "Type 2 diabetes with CKD: 'with' presumes a causal link; N18.x kept for the stage")
        drop("E11.9", "R4", "E11.9 (without complications) is invalid alongside a complication code")

    # R7/R8 long-term drug therapy
    if "Z79.4" in c and (on("R7") or on("R8")):
        if on("R7") and (c & T1DM) and not (c & (T2DM_CODES | OTHER_DM)):
            drop("Z79.4", "R7", "Insulin is inherent to type 1 diabetes; Z79.4 is not assigned")
        elif on("R8") and not (c & DIABETES):
            drop("Z79.4", "R8", "Long-term insulin use reported only with a diabetes diagnosis")
            flags.append("Insulin documented without a diabetes diagnosis - query provider")
    if on("R8") and "Z79.84" in c and not (c & DIABETES):
        drop("Z79.84", "R8", "Oral hypoglycemic status code needs a diabetes diagnosis")

    # R5 specificity within a family
    if on("R5") and "F33.1" in c:
        drop("F32.A", "R5", "Specific recurrent MDD code supersedes unspecified depression")

    # R9 BMI only with a weight diagnosis
    if on("R9") and bmi is not None and bmi_code(bmi):
        weight_dx = next((x for x in ("E66.9", "E66.01") if x in c), None)
        if weight_dx:
            add(bmi_code(bmi), "R9", f"BMI {bmi} reported with weight diagnosis {weight_dx}")
        else:
            _log(audit, "R9", "not coded", f"BMI {bmi} documented but no associated weight diagnosis")

    # R10 integral symptoms
    if on("R10") and "R05.9" in c and c & RESP_DX:
        drop("R05.9", "R10", "Cough is integral to the confirmed respiratory diagnosis")
    for sym, dx, label in INTEGRAL:
        if on("R10") and sym in c and c & dx:
            drop(sym, "R10", f"{label} is integral to the confirmed diagnosis")

    # R11 laterality
    if on("R11") and "M17.10" in c:
        flags.append("Laterality not documented for knee osteoarthritis - query provider for right/left/bilateral")
        _log(audit, "R11", "flagged", "M17.10 is an unspecified-laterality code")
    if on("R11") and "M16.10" in c:
        flags.append("Laterality not documented for hip osteoarthritis - query provider for right/left/bilateral")
        _log(audit, "R11", "flagged", "M16.10 is an unspecified-laterality code")

    # R12 preventive exam
    if on("R12") and "Z00.00" in c and abnormal_findings:
        drop("Z00.00", "R12", "Abnormal findings documented")
        add("Z00.01", "R12", "Preventive exam with abnormal findings")

    ordered = sorted(c, key=lambda x: (not x.startswith("Z00"), x))
    return RulesResult(codes=ordered, audit=audit, flags=flags)


_BMI = re.compile(r"\bBMI[:\s]*([0-9]{2}(?:\.[0-9])?)\b")


def extract_facts(text: str) -> dict:
    m = _BMI.search(text)
    bmi = float(m.group(1)) if m else None
    low = text.lower()
    abnormal = "abnormal findings" in low and "no abnormal findings" not in low
    return {"bmi": bmi, "abnormal_findings": abnormal}
