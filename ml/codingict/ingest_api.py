"""POST /ingest/document?filename=&expect= : secure intake, layout, class, canonical record and route."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from .ingest import Rejected, process
from .intake import MAX_BYTES, IntakeError

router = APIRouter(prefix="/ingest", tags=["ingest"])


@router.post("/document")
async def document(request: Request, filename: str = "", expect: str | None = None) -> dict:
    from .api import ws
    data = await request.body()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "file too large")
    try:
        return process(data, filename, store_root=ws().root, expect=expect)
    except Rejected as e:
        raise HTTPException(422, str(e))
    except IntakeError as e:
        raise HTTPException(422, str(e))
