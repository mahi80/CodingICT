"""HTTP endpoints for document intake. Kept apart from api.py so that file stays small.

The file is sent as the raw request body (not multipart), with the original name in ?filename=.
The name is only used as a hint; the type comes from the file's first bytes. File content is
never logged, and nothing is stored: the extracted text goes back to the browser, which then
runs it through the normal /encounters endpoint like any pasted note."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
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
            "ocr": intake.ocr_available(), "types": ["pdf", "docx", "png", "jpeg", "tiff", "txt", "csv", "sas7bdat", "xpt", "sas"]}


@router.post("/document")
async def document(request: Request, filename: str = "") -> dict:
    data = await _body(request)
    try:
        return await run_in_threadpool(intake.extract_document, data, filename)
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
async def sas_dataset(request: Request, filename: str = "", note_column: str | None = None) -> dict:
    """A SAS dataset (.sas7bdat or .xpt) read as a batch of encounters, like a CSV."""
    data = await _body(request)
    try:
        return await run_in_threadpool(sas_connector.parse_dataset, data, filename, note_column)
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
    """{"bill": <result of /intake/bill>, "policy": {...}, "room_days": 3} -> payable estimate with every step shown."""
    from . import policy
    try:
        body = await request.json()
        return await run_in_threadpool(policy.calculate, body["bill"], body["policy"], body.get("room_days"))
    except (KeyError, TypeError, ValueError) as e:
        raise HTTPException(422, f"Need bill and policy: {e}") from e
