"""GET/POST /stp/{model}: the straight-through-processing report. See stp.py.

Computing it assembles every note in the model's held-out test file, which takes minutes on a small server, so POST starts a
background job and returns at once; GET shows the stored report and the job state.
"""
from __future__ import annotations

import json
import threading
import time

from fastapi import APIRouter, HTTPException

from . import stp

router = APIRouter(prefix="/stp", tags=["stp"])
_jobs: dict[str, dict] = {}
_lock = threading.Lock()


def _stored(w, model: str) -> dict | None:
    p = w.model_dir(w.resolve(model)) / "report.json"
    return json.loads(p.read_text()).get("stp") if p.exists() else None


@router.get("/{model}")
async def get_stp(model: str) -> dict:
    """The stored report (or null) and the state of any running job: {"status": "running" | "done" | "error"}."""
    from .api import ws
    try:
        return {"stp": _stored(ws(), model), "job": _jobs.get(model)}
    except (FileNotFoundError, KeyError) as e:
        raise HTTPException(404, "unknown model") from e


@router.post("/{model}", status_code=202)
async def compute_stp(model: str, target: float = stp.TARGET_SELECTIVE_RISK) -> dict:
    """Start computing the report from the model's held-out test set. Poll GET until the job is done."""
    from .api import ws
    if not 0 < target < 1:
        raise HTTPException(422, "target must be between 0 and 1")
    w = ws()
    try:
        w.model_dir(w.resolve(model)).stat()
    except (FileNotFoundError, KeyError) as e:
        raise HTTPException(404, "unknown model") from e
    with _lock:
        if (_jobs.get(model) or {}).get("status") == "running":
            return {"job": _jobs[model]}
        _jobs[model] = job = {"status": "running", "started": time.time()}

    def work() -> None:
        try:
            stp.for_model(w, model, target)
            job.update(status="done", finished=time.time())
        except Exception as e:  # noqa: BLE001 - surfaced to the page, not swallowed
            job.update(status="error", error=str(e)[:300], finished=time.time())

    threading.Thread(target=work, daemon=True).start()
    return {"job": job}
