"""EHR document intake (M13): read a FHIR R4, HL7 v2 or C-CDA document, then optionally code it.

POST /interop/read  : read only. Returns the note text, date of service, setting, payer, findings and what is missing.
POST /interop/code  : read, then run the coding flow on the note as an encounter, with its own date of service and
                      payer. Inpatient and emergency documents, and documents without note text, are not coded; the
                      response says why, for a person to pick up.
The body is the raw document. `format` is optional (fhir, hl7v2, ccda); otherwise it is detected from the content.
"""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Request

from . import interop

router = APIRouter(prefix="/interop", tags=["interop"])
FORMATS = {"fhir", "hl7v2", "ccda"}


async def _read(request: Request, format: str | None) -> interop.Inbound:
    if format and format not in FORMATS:
        raise HTTPException(422, f"format must be one of {', '.join(sorted(FORMATS))}")
    data = await request.body()
    if len(data) > interop.MAX_BYTES:
        raise HTTPException(413, "document too large")
    try:
        return interop.read(data, format)
    except interop.InteropError as e:
        raise HTTPException(422, str(e)) from None


@router.post("/read")
async def read(request: Request, format: str | None = None) -> dict:
    return (await _read(request, format)).to_dict()


@router.post("/code")
async def code(request: Request, format: str | None = None, flow_id: str = "autonomous-coding",
               x_user_email: str | None = Header(default=None)) -> dict:
    from .api import _guard, ws
    from .case_registry import attach_encounter
    doc = await _read(request, format)
    out = {"document": doc.to_dict()}
    if doc.setting in ("inpatient", "emergency"):
        return out | {"status": "route_to_person",
                      "reason": f"{doc.setting} coding is not supported; a coder must handle this document"}
    if len(doc.note_text) < 20:
        return out | {"status": "route_to_person", "reason": "the document has no note text to code"}
    w = ws()
    payer, notes, payer_record = _payer(w.root, doc.payer, doc.date_of_service)
    res = _guard(w.submit, doc.note_text[:50000], flow_id, None, x_user_email, payer, doc.date_of_service, None)
    if res.get("encounter_id"):
        res["case_id"] = attach_encounter(w, res["encounter_id"], x_user_email, payer, doc.date_of_service)
    if doc.setting == "unknown":
        notes.append("the source did not say the visit was outpatient; check the setting")
    return out | {"status": "coded", "payer": payer, "payer_record": payer_record, "notes": notes, "encounter": res}


def _payer(root, name: str | None, as_of: str | None) -> tuple[str | None, list[str], str | None]:
    """(edit pack, notes, payer master record) for the source's payer name. The name is matched exactly (case and
    spacing aside) against the payer master's names and aliases in force on the date of service, then against the
    built-in payer ids. A name is never guessed into an id."""
    from . import customer_config
    from .edits import PAYERS
    if not name:
        return None, [], None
    rec = customer_config.payer_by_name(root, name, as_of)
    if rec is not None:
        pack = rec["content"].get("edit_pack")
        if pack:
            return pack, [], rec["record_id"]
        return None, [(f"the source's payer {name!r} is {rec['record_id']} in the payer master, which names no edit "
                       "pack; payer policy checks were not applied")], rec["record_id"]
    key = name.strip().lower()
    if key in PAYERS:
        return key, [], None
    return None, [f"the source's payer {name!r} is not in the payer master; payer policy checks were not applied"], None
