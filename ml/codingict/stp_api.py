"""GET/POST /stp/{model}: the straight-through-processing report. See stp.py."""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool

from . import stp

router = APIRouter(prefix="/stp", tags=["stp"])


@router.get("/{model}")
async def get_stp(model: str) -> dict:
    """The stored report, or {"stp": null} if it has not been computed for this model yet."""
    from .api import ws
    try:
        p = ws().model_dir(ws().resolve(model)) / "report.json"
        return {"stp": json.loads(p.read_text()).get("stp") if p.exists() else None}
    except (FileNotFoundError, KeyError) as e:
        raise HTTPException(404, "unknown model") from e


@router.post("/{model}")
async def compute_stp(model: str, target: float = stp.TARGET_SELECTIVE_RISK) -> dict:
    """Compute the report from the model's held-out test set. Takes a few seconds."""
    from .api import ws
    if not 0 < target < 1:
        raise HTTPException(422, "target must be between 0 and 1")
    try:
        return {"stp": await run_in_threadpool(stp.for_model, ws(), model, target)}
    except (FileNotFoundError, KeyError) as e:
        raise HTTPException(404, "unknown model or no held-out test file for it") from e
