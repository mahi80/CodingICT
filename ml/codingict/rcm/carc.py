"""Claim adjustment reason codes grouped into the work they create. Only codes whose meaning is well established are
listed; anything else is 'other' and goes to a person. Group codes: CO contractual obligation, PR patient
responsibility, OA other adjustment, PI payer initiated."""
from __future__ import annotations

CARC = {
    "1": ("patient", "Deductible"), "2": ("patient", "Coinsurance"), "3": ("patient", "Co-payment"),
    "4": ("coding", "Procedure code inconsistent with the modifier, or a required modifier is missing"),
    "11": ("coding", "Diagnosis inconsistent with the procedure"),
    "16": ("information", "Claim lacks information or has submission/billing errors"),
    "18": ("duplicate", "Exact duplicate claim or service"),
    "22": ("coordination", "May be covered by another payer (coordination of benefits)"),
    "27": ("eligibility", "Expenses incurred after coverage terminated"),
    "29": ("timely_filing", "The time limit for filing has expired"),
    "45": ("contractual", "Charge exceeds fee schedule or maximum allowable"),
    "50": ("medical_necessity", "Not deemed a medical necessity by the payer"),
    "96": ("non_covered", "Non-covered charge"),
    "97": ("bundled", "Payment included in the allowance for another service or procedure"),
    "197": ("authorization", "Precertification, authorization or notification absent"),
    "204": ("non_covered", "Service not covered under the patient's current benefit plan"),
}

ACTION = {
    "patient": "Bill the patient for their share",
    "contractual": "Post the contractual write-off; no rework",
    "coding": "Coder reviews the chart; send a corrected claim if the documentation supports it",
    "bundled": "Coder checks whether a modifier is supported by the documentation; otherwise accept",
    "information": "Fix the missing or wrong data and send a corrected claim",
    "duplicate": "Check whether the original claim was paid; no resubmission if it was",
    "coordination": "Find the primary payer and bill it first",
    "eligibility": "Check coverage dates; bill the right payer or the patient",
    "timely_filing": "Look for proof of timely filing; otherwise a write-off needs approval",
    "medical_necessity": "Prepare an appeal with the chart evidence, or bill the patient if a waiver was signed",
    "non_covered": "Check the benefit plan; bill the patient if they were told in advance",
    "authorization": "Find the authorization number or ask for a retro-authorization; then appeal",
    "other": "A person reviews the remittance",
}
NO_WORK = {"contractual"}


def explain(group: str, reason: str) -> dict:
    cat, text = CARC.get(str(reason), ("other", f"Reason code {reason}"))
    if group == "PR" and cat not in ("patient",):
        cat = cat if cat != "other" else "patient"
    return {"group": group, "reason": str(reason), "category": cat, "text": text, "action": ACTION[cat],
            "needs_work": cat not in NO_WORK}
