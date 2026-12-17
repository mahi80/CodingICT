"""Claim-file checklist for an Indian health claim, and the missing-document letter.

The list is a desk setting (insurers and TPAs differ); these defaults cover what a cashless final claim and a
reimbursement claim usually need. A letter lists only what is still missing, and a reminder date is set by the desk's
own reminder interval, not by any regulation.
"""
from __future__ import annotations

import datetime as dt

DOCS = {
    "claim_form": "Claim form, signed",
    "id_proof": "Photo ID and health card (e-card)",
    "preauth_letter": "Pre-authorisation approval letter",
    "discharge_summary": "Discharge summary",
    "final_bill": "Final hospital bill with itemised break-up",
    "pharmacy_bills": "Pharmacy bills with prescriptions",
    "investigation_reports": "Investigation reports (lab, scans)",
    "payment_receipts": "Payment receipts",
    "bank_details": "Cancelled cheque or bank details for payment (KYC)",
    "fir_or_mlc": "Police report or medico-legal certificate (accident cases only)",
}
REQUIRED = {
    "cashless": ["claim_form", "id_proof", "preauth_letter", "discharge_summary", "final_bill", "pharmacy_bills", "investigation_reports"],
    "reimbursement": ["claim_form", "id_proof", "discharge_summary", "final_bill", "pharmacy_bills", "investigation_reports",
                      "payment_receipts", "bank_details"],
}
REMIND_DAYS = 7


def checklist(route: str, received: dict, accident: bool = False) -> dict:
    need = list(REQUIRED[route]) + (["fir_or_mlc"] if accident else [])
    items = [{"doc": d, "label": DOCS[d], "received": d in received, "file": (received.get(d) or {}).get("name")} for d in need]
    missing = [i for i in items if not i["received"]]
    return {"route": route, "items": items, "missing": [m["doc"] for m in missing], "complete": not missing}


def letter(claim: dict, missing: list[str], today: dt.date | None = None, remind_days: int = REMIND_DAYS) -> dict:
    today = today or dt.date.today()
    remind = today + dt.timedelta(days=remind_days)
    lines = [f"Claim {claim['id']} for {claim['patient']} at {claim['hospital']}",
             "", "To settle this claim we still need:"]
    lines += [f"  {n}. {DOCS[d]}" for n, d in enumerate(missing, start=1)]
    lines += ["", "Please send them quoting the claim number. The claim is on hold until they arrive; "
              f"we will remind you on {remind.isoformat()} if they have not.", ""]
    return {"text": "\n".join(lines), "missing": missing, "remind_on": remind.isoformat()}
