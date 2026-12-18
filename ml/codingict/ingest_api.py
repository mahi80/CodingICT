"""POST /ingest/document?filename=&expect= : secure intake, layout, class, canonical record and route."""
from __future__ import annotations

import hashlib
import time

from fastapi import APIRouter, Header, HTTPException, Request
from pydantic import BaseModel, Field

from .ingest import Rejected, process
from .intake import MAX_BYTES, IntakeError
from .llm import LLMError

router = APIRouter(prefix="/ingest", tags=["ingest"])


class Erased(ValueError):
    """The document was erased from this workspace, so it is not taken in again."""


def refuse_erased(data: bytes) -> None:
    """Raise Erased when these exact bytes are a document whose content was erased from this workspace, whether a
    person asked for that or the retention period ran out. Call it before the file is stored or read.

    Without this, an upload of the same file put the original back on disk while its reading still said "erased":
    the erasure was undone, and the retention sweep, which goes by readings that are not yet erased, never removed
    the copy. Whether a document may come back after its retention period is the owner's decision; until it is
    made, it does not."""
    when = extractions().erased(hashlib.sha256(data).hexdigest())
    if when:
        day = time.gmtime(when)
        raise Erased(f"This document was erased from this workspace on {day.tm_mday} {time.strftime('%b %Y', day)}. "
                     "It is not stored or read again.")


@router.post("/document")
async def document(request: Request, filename: str = "", expect: str | None = None, engine: str = "auto",
                   assemble: bool = False, x_file_name: str | None = Header(default=None)) -> dict:
    """The file is the body. Its name comes in the X-File-Name header, percent-encoded, so that it is in no address
    and no request log; `?filename=` is still read for callers that send it there."""
    from .api import ws
    from .intake import upload_name
    data = await request.body()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "file too large")
    try:
        filename = upload_name(x_file_name, filename)
    except IntakeError as e:
        raise HTTPException(422, str(e)) from None
    try:
        refuse_erased(data)
    except Erased as e:
        raise HTTPException(409, str(e)) from None
    try:
        out = process(data, filename, store_root=ws().root, expect=expect, engine=engine)
        ext = extractions().record(out, filename, (request.headers.get("x-user-email") or "local-user").lower())
        out["extraction"] = {"sha256": ext["sha256"], "version": ext["version"], "id": ext["id"]}
        if assemble:
            out["assembly"] = _assemble(out, filename)
            if out["assembly"]["needs_person"]:
                out["route"] = "human_review"
                out["reasons"] = out["reasons"] + out["assembly"]["reasons"]
        return out
    except Rejected as e:
        raise HTTPException(422, str(e))
    except IntakeError as e:
        raise HTTPException(422, str(e))
    except LLMError as e:
        raise HTTPException(503, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


def _cases():
    from .api import ws
    from .ingest.assemble import Cases
    return Cases(ws().root / "cases.sqlite")


def _assemble(out: dict, filename: str, sender: str | None = None) -> dict:
    """Attach each patient's pages to the right case; one upload can hold several patients. `sender` is the system
    that posted the file (inbound_api.py): it is kept with the document, and it is the actor in the case registry."""
    from .ingest.assemble import identity, page_texts, split
    pages = page_texts(out["text"], out["layout"]["blocks"])
    segs = split(pages) if len(pages) > 1 else [{"pages": [1], "identity": identity(out["text"])}]
    cases = _cases()
    results, reasons = [], []
    for s in segs:
        doc = {"sha256": out["file"]["sha256"], "filename": filename or "upload", "type": out["class"]["label"],
               "pages": s["pages"] if len(segs) > 1 else None, **({"sender": sender} if sender else {})}
        r = cases.attach(doc, s["identity"])
        from .case_registry import attach_intake
        results.append({"case_id": r["case"]["id"], "patient": r["case"]["patient"], "pages": s["pages"], "how": r["how"],
                        "duplicate": r["duplicate"], "conflict": r["conflict"], "new": r["new"],
                        "canonical_case_id": attach_intake(r["case"]["id"], s["identity"], sender or "intake")})
        if r["duplicate"]:
            reasons.append(f"this file is already in case {r['case']['id']}; it was not added again")
        if r["conflict"]:
            reasons.append(f"case {r['case']['id']}: the ID matches but the name does not")
        if r["new"] and r["case"]["flags"]:
            reasons.extend(r["case"]["flags"])
    if len(segs) > 1:
        reasons.append(f"this file holds {len(segs)} patients; split into {len(segs)} cases by page")
    return {"segments": results, "reasons": reasons, "needs_person": bool(reasons)}


@router.get("/cases")
def case_list() -> list[dict]:
    return _cases().list()


@router.get("/cases/{cid}")
def case_one(cid: str) -> dict:
    try:
        return _cases().get(cid)
    except LookupError as e:
        raise HTTPException(404, str(e))


class Move(BaseModel):
    sha256: str = Field(min_length=16, max_length=64)
    to: str = Field(min_length=3, max_length=40)


@router.post("/cases/{cid}/move")
def case_move(cid: str, body: Move) -> dict:
    try:
        return _cases().move(cid, body.sha256, body.to)
    except LookupError as e:
        raise HTTPException(404, str(e))


@router.get("/engines")
def engines() -> dict:
    import shutil
    from .ingest.llm_ocr import config
    from .ingest.ocria import status
    return {"tesseract": bool(shutil.which("tesseract")), "llm": config(), "ocria": status()}


def extractions():
    from . import tenant as tenancy
    from .api import ws
    from .ingest.extractions import ExtractionStore
    return ExtractionStore(ws().root / "extractions.sqlite", tenancy.current.get() or "default")


def _ext_call(fn, *a, **k):
    from .ingest.extractions import ExtractionError
    try:
        return fn(*a, **k)
    except LookupError:
        raise HTTPException(404, "no reading stored for that document")
    except ExtractionError as e:
        raise HTTPException(409, str(e))


class Change(BaseModel):
    field: str = Field(max_length=120)
    before: object = None
    after: object = None


class Correction(BaseModel):
    changes: list[Change] = Field(min_length=1, max_length=50)
    reason: str = Field(min_length=1, max_length=500)


class Erase(BaseModel):
    reason: str = Field(min_length=1, max_length=500)
    confirm: bool = False


@router.get("/extractions/{sha256}")
def extraction(sha256: str, version: int | None = None) -> dict:
    """The latest reading of a document with its version list and history, or one earlier version."""
    if version is not None:
        return _ext_call(extractions().version, sha256, version)
    return _ext_call(extractions().summary, sha256)


@router.post("/extractions/{sha256}/corrections")
def correct(sha256: str, body: Correction, x_user_email: str | None = Header(default=None)) -> dict:
    """Fix a reading: each change names the field and its value before and after; the original is kept."""
    return _ext_call(extractions().correct, sha256, (x_user_email or "local-user").lower(),
                     [c.model_dump() for c in body.changes], body.reason)


@router.get("/corrections")
def corrections(limit: int = 500) -> list[dict]:
    """Every recorded correction (field, before, after, who, why): for measuring and improving the readers."""
    return extractions().corrections(min(max(1, limit), 5000))


@router.post("/extractions/{sha256}/erase")
def erase(sha256: str, body: Erase, x_user_email: str | None = Header(default=None)) -> dict:
    """Erase this document's content in every version and its stored original; keeps a tombstone. Irreversible."""
    from .api import ws
    if not body.confirm:
        raise HTTPException(400, "erasing cannot be undone: send confirm=true")
    return _ext_call(extractions().erase, sha256, (x_user_email or "local-user").lower(), body.reason, ws().root)


@router.post("/extractions/sweep")
def sweep(x_user_email: str | None = Header(default=None)) -> dict:
    """Erase readings older than CODINGICT_EXTRACTION_RETENTION_DAYS (nothing when it is unset)."""
    from .api import ws
    return extractions().sweep((x_user_email or "retention-sweep").lower(), ws().root)
