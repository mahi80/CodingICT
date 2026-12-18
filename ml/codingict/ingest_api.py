"""POST /ingest/document?filename=&expect= : secure intake, layout, class, canonical record and route."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .ingest import Rejected, process
from .intake import MAX_BYTES, IntakeError
from .llm import LLMError

router = APIRouter(prefix="/ingest", tags=["ingest"])


@router.post("/document")
async def document(request: Request, filename: str = "", expect: str | None = None, engine: str = "auto",
                   assemble: bool = False) -> dict:
    from .api import ws
    data = await request.body()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "file too large")
    try:
        out = process(data, filename, store_root=ws().root, expect=expect, engine=engine)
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


def _assemble(out: dict, filename: str) -> dict:
    """Attach each patient's pages to the right case; one upload can hold several patients."""
    from .ingest.assemble import identity, page_texts, split
    pages = page_texts(out["text"], out["layout"]["blocks"])
    segs = split(pages) if len(pages) > 1 else [{"pages": [1], "identity": identity(out["text"])}]
    cases = _cases()
    results, reasons = [], []
    for s in segs:
        doc = {"sha256": out["file"]["sha256"], "filename": filename or "upload", "type": out["class"]["label"],
               "pages": s["pages"] if len(segs) > 1 else None}
        r = cases.attach(doc, s["identity"])
        from .case_registry import attach_intake
        results.append({"case_id": r["case"]["id"], "patient": r["case"]["patient"], "pages": s["pages"], "how": r["how"],
                        "duplicate": r["duplicate"], "conflict": r["conflict"], "new": r["new"],
                        "canonical_case_id": attach_intake(r["case"]["id"], s["identity"], "intake")})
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
