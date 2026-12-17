"""POST /ingest/document?filename=&expect= : secure intake, layout, class, canonical record and route."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from .ingest import Rejected, process
from .intake import MAX_BYTES, IntakeError
from .llm import LLMError

router = APIRouter(prefix="/ingest", tags=["ingest"])


@router.post("/document")
async def document(request: Request, filename: str = "", expect: str | None = None, engine: str = "auto") -> dict:
    from .api import ws
    data = await request.body()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "file too large")
    try:
        return process(data, filename, store_root=ws().root, expect=expect, engine=engine)
    except Rejected as e:
        raise HTTPException(422, str(e))
    except IntakeError as e:
        raise HTTPException(422, str(e))
    except LLMError as e:
        raise HTTPException(503, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.get("/engines")
def engines() -> dict:
    import shutil
    from .ingest.llm_ocr import config
    return {"tesseract": bool(shutil.which("tesseract")), "llm": config()}
