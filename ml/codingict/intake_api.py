"""HTTP endpoints for document intake. Kept apart from api.py so that file stays small.

The file is sent as the raw request body (not multipart), with the original name in the X-File-Name
header (percent-encoded), which keeps it out of addresses and request logs; ?filename= is still read.
The name is only used as a hint; the type comes from the file's first bytes. File content is
never logged, and nothing is stored: the extracted text goes back to the browser, which then
runs it through the normal /encounters endpoint like any pasted note."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from . import intake, sas_connector

router = APIRouter(prefix="/intake", tags=["intake"])


async def _body(request: Request) -> bytes:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > intake.MAX_BYTES:
        raise HTTPException(413, f"The file is larger than {intake.MAX_BYTES // (1024 * 1024)} MB.")
    chunks, size = [], 0
    async for c in request.stream():
        size += len(c)
        if size > intake.MAX_BYTES:
            raise HTTPException(413, f"The file is larger than {intake.MAX_BYTES // (1024 * 1024)} MB.")
        chunks.append(c)
    return b"".join(chunks)


@router.get("/limits")
def limits() -> dict:
    return {"max_mb": intake.MAX_BYTES // (1024 * 1024), "max_pages": intake.MAX_PAGES, "max_csv_rows": intake.MAX_CSV_ROWS,
            "ocr": intake.ocr_available(), "types": ["pdf", "docx", "xlsx", "png", "jpeg", "tiff", "txt", "csv", "sas7bdat", "xpt", "sas"]}


@router.post("/document")
async def document(request: Request, filename: str = "", x_file_name: str | None = Header(default=None)) -> dict:
    """The name comes in the X-File-Name header (percent-encoded), so that it is in no address and no request log;
    `?filename=` is still read."""
    data = await _body(request)
    try:
        return await run_in_threadpool(intake.extract_document, data, intake.upload_name(x_file_name, filename))
    except intake.IntakeError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/csv")
async def csv_batch(request: Request, note_column: str | None = None) -> dict:
    data = await _body(request)
    try:
        return await run_in_threadpool(intake.parse_csv, data, note_column)
    except intake.IntakeError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/sas")
async def sas_dataset(request: Request, filename: str = "", note_column: str | None = None,
                      x_file_name: str | None = Header(default=None)) -> dict:
    """A SAS dataset (.sas7bdat or .xpt) read as a batch of encounters, like a CSV."""
    data = await _body(request)
    try:
        return await run_in_threadpool(sas_connector.parse_dataset, data, intake.upload_name(x_file_name, filename), note_column)
    except intake.IntakeError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/sas-program")
async def sas_program(request: Request) -> dict:
    """A SAS program or log: formats, code lists and what could not be converted."""
    data = await _body(request)
    try:
        return await run_in_threadpool(sas_connector.parse_program, intake._decode(data)[0])
    except intake.IntakeError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/bill")
async def hospital_bill(request: Request) -> dict:
    """Text of an Indian hospital bill or TPA sheet -> fields, itemised charges, totals check."""
    from .bill import parse_bill
    data = await _body(request)
    try:
        return await run_in_threadpool(parse_bill, intake._decode(data)[0])
    except intake.IntakeError as e:
        raise HTTPException(422, str(e)) from e


@router.post("/policy-calc")
async def policy_calc(request: Request) -> dict:
    """Bill estimate from a registered policy rule (policy_ref/rule_id) or inline policy schedule.

    Returns the staged result: policy_interpretation, eligibility, benefit_calculation and
    payment_authorisation. A conflict between applicable registered policies is returned as a
    conflict state for a person, never resolved silently.
    """
    from .policies import estimate_bill, get_registry
    from .policies.registry import NoEffectiveRule

    def _run(body: dict) -> dict:
        bill = body["bill"]
        common = {
            "market": body.get("market", "IN"),
            "as_of": body.get("as_of"),
            "service_date": body.get("service_date") or body.get("date_of_service"),
            "payer": body.get("payer"),
            "product": body.get("product"),
            "tenant": body.get("tenant"),
            "policy_ref": body.get("policy_ref") or body.get("rule_id"),
            "admission_date": body.get("admission_date"),
            "policy_start": body.get("policy_start"),
            "history": body.get("history"),
            "room_days": body.get("room_days"),
        }
        if body.get("policy") is not None:
            return estimate_bill(bill, body["policy"], provenance=body.get("provenance"), **common)
        import os
        if (os.environ.get("CODINGICT_RULE_REGISTRY") or "").strip():
            registry = get_registry()
        else:
            from .api import ws
            registry = get_registry(ws().root)
        try:
            return estimate_bill(bill, registry=registry, **common)
        except NoEffectiveRule:
            if common.get("policy_ref"):
                raise
            if not body.get("use_registry"):
                raise KeyError("policy")
            raise

    try:
        body = await request.json()
        if not isinstance(body, dict) or "bill" not in body:
            raise KeyError("bill")
        return await run_in_threadpool(_run, body)
    except NoEffectiveRule as e:
        raise HTTPException(404, str(e)) from e
    except (KeyError, TypeError, ValueError) as e:
        raise HTTPException(422, f"Need bill and policy or an effective policy rule: {e}") from e
