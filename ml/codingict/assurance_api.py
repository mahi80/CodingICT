"""Intelligence Assurance endpoints (Milestone 12).

GET  /assurance                  this week's report, controls in force and the log's chain check
GET  /assurance/report?week=     the report for an ISO week (2026-W51)
POST /assurance/run              re-verify auto-coded claims not yet checked, now (admin)
POST /assurance/restore          turn automation back on for a family or the whole workspace (admin, with a reason)
GET  /assurance/drift            drift of the last days against the weeks before (drift.py); read only
POST /assurance/drift/check      measure now and raise an operations alert for each signal at its alert level (admin)
With CODINGICT_ASSURANCE_SECONDS > 0 a background worker runs on that interval for every workspace.
"""
from __future__ import annotations

import os
import threading

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from .assurance import Controls, TamperedError, run_once
from .assurance.report import report as weekly
from .assurance.store import AssuranceStore

_stop = threading.Event()


def _market(root) -> str:
    """The market the checks run for. A workspace not yet set to one market is checked as US, as the second look is."""
    from . import market
    m = market.get(root)["market"]
    return m if m in ("US", "IN") else "US"


def _workspaces() -> list:
    from . import tenant as tenancy
    from .api import ARTIFACTS, _shared_ws, _tenant_ws
    out = [_shared_ws()]
    if tenancy.enabled() and (ARTIFACTS / "tenants").is_dir():
        out += [_tenant_ws(p.name) for p in sorted((ARTIFACTS / "tenants").iterdir()) if (p / "workflow.sqlite").exists()]
    return out


def _loop(every: float) -> None:
    while not _stop.wait(every):
        from . import ops_alerts
        for w in _workspaces():
            try:
                ops_alerts.check_integrity(w.root)
                run_once(w, _market(w.root))
                from . import drift, ladder_ops
                drift.check(w)
                ladder_ops.timer(w)
            except Exception as e:  # noqa: BLE001 - never kill the worker; the next tick tries again
                print(f"assurance worker: {type(e).__name__}", flush=True)
                ops_alerts.worker_failed(w.root, "assurance", e)


def _start() -> None:
    every = float(os.environ.get("CODINGICT_ASSURANCE_SECONDS", "0") or 0)
    if every > 0:
        threading.Thread(target=_loop, args=(every,), name="assurance-worker", daemon=True).start()


router = APIRouter(prefix="/assurance", tags=["assurance"], on_startup=[_start])


class Restore(BaseModel):
    family: str | None = Field(default=None, pattern=r"^[A-Z][0-9A-Z]{2}$")
    reason: str = Field(min_length=3, max_length=1000)


def _report(week: str | None) -> dict:
    from .api import ws
    try:
        return weekly(ws().root, week)
    except TamperedError as e:
        from . import ops_alerts
        ops_alerts.raise_alert(ws().root, "integrity.assurance", "critical", "assurance log altered", str(e), "integrity")
        raise HTTPException(409, f"{e}: the assurance log has been altered; investigate before trusting it") from e


@router.get("")
def status() -> dict:
    return _report(None)


@router.get("/report")
def report(week: str | None = None) -> dict:
    return _report(week)


@router.post("/run")
def run(x_user_email: str | None = Header(default=None)) -> dict:
    from .api import _admin_gate, ws
    _admin_gate(x_user_email)
    w = ws()
    return run_once(w, _market(w.root))


@router.post("/restore")
def restore(body: Restore, x_user_email: str | None = Header(default=None)) -> dict:
    from .api import _admin_gate, ws
    _admin_gate(x_user_email)
    root = ws().root
    c = Controls(root)
    held = c.load()
    if body.family and body.family not in (held.get("families") or {}):
        raise HTTPException(409, f"{body.family} is not paused")
    if not body.family and not held.get("all"):
        raise HTTPException(409, "auto-coding is not paused for the whole workspace")
    out = c.restore(body.family)
    AssuranceStore(root).append("restored", {"family": body.family or "(all)", "by": (x_user_email or "local-user").lower(),
                                             "reason": body.reason})
    return out


@router.get("/drift")
def drift_now() -> dict:
    from . import drift
    from .api import ws
    return drift.measure(ws())


@router.post("/drift/check")
def drift_check(x_user_email: str | None = Header(default=None)) -> dict:
    from . import drift
    from .api import _admin_gate, ws
    _admin_gate(x_user_email)
    return drift.check(ws())
