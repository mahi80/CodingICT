"""The door other systems send documents through.

POST /inbound/documents   body: one FHIR R4, HL7 v2 or C-CDA document, as it is
                          header x-integration-key: a key made on the Connections page (see integrations.py)

The web service puts this at https://<site>/inbound/documents and passes on `Authorization: Bearer <key>`; the API
itself is not on the internet. The key is the only credential: there is no signed-in person, so the key decides the
workspace, and the document goes through the workspace's coding flow like any note. The reply says what was read and
what the flow did, without the note text.

  200  {"id", "status": "coded" | "route_to_person", ...}     received; "route_to_person" means a coder must pick it up
  401  no key, a revoked key, or one this server never made   (one message for all three)
  409  the same bytes are still being worked on               (Retry-After)
  413  larger than 2 MB        422  not a document this server reads; do not resend it
  429  too many messages a minute from this key               (Retry-After)
  503  the workspace cannot code right now; resend later

The same bytes sent again with the same key get the first reply again, with "duplicate": true. Nothing is coded twice.
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
from collections import deque
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import integrations, interop
from . import tenant as tenancy
from .db import DEFAULT_TENANT

router = APIRouter(tags=["inbound"])
logger = logging.getLogger("codingict.inbound")
FLOW = "autonomous-coding"                       # the workspace's own coding flow; a key cannot pick another
REFUSED = "missing or invalid integration key"   # one answer whatever was wrong with the key
_HITS: dict[str, deque] = {}
_HITS_LOCK = threading.Lock()


def per_minute() -> int:
    try:
        return max(1, int(os.environ.get("INBOUND_PER_MINUTE", "60")))
    except ValueError:
        return 60


def _wait(kid: str, now: float) -> float:
    """Seconds this key must wait before its next message, 0 when it may go ahead."""
    with _HITS_LOCK:
        q = _HITS.setdefault(kid, deque())
        while q and now - q[0] >= 60:
            q.popleft()
        if len(q) >= per_minute():
            return 60 - (now - q[0])
        q.append(now)
        return 0.0


def workspace_named(token: str | None, artifacts: Path) -> str | None:
    """The workspace a key names, when it could hold that key: for the tenant middleware. Never creates a workspace
    for a name that only appears in a key. None means refuse."""
    parsed = integrations.parse(token)
    if parsed is None:
        return None
    name = parsed[0]
    if not tenancy.enabled():
        return name if name == DEFAULT_TENANT else None
    return name if name != DEFAULT_TENANT and (Path(artifacts) / "tenants" / name).is_dir() else None


def store() -> integrations.Integrations:
    from .api import ws
    return integrations.store_for(str(ws().root))


def _door(token: str | None) -> tuple[integrations.Integrations, dict]:
    from .api import ARTIFACTS
    parsed = integrations.parse(token)
    if parsed is None or workspace_named(token, ARTIFACTS) is None:
        raise HTTPException(401, REFUSED)
    s = store()                       # the workspace the middleware set from the key, or the shared one
    if s.tenant != parsed[0]:
        raise HTTPException(401, REFUSED)
    key = s.check(parsed[1], parsed[2])
    if key is None:
        raise HTTPException(401, REFUSED)
    return s, key


def _source_ref(doc: interop.Inbound) -> str | None:
    ids = doc.source_ids or {}
    ref = ids.get("message_control_id") or ids.get("document") or ids.get("bundle") or (ids.get("documents") or [None])[0]
    return str(ref)[:80] if ref else None


def _reply(mid: str, doc: interop.Inbound, out: dict) -> dict:
    enc = out.get("encounter") or {}
    result = enc.get("result") or {}
    reply = {"id": mid, "status": out["status"], "format": doc.source_format, "document_type": doc.document_type,
             "source_ref": _source_ref(doc), "date_of_service": doc.date_of_service, "setting": doc.setting,
             "payer": doc.payer, "unresolved": doc.unresolved, "notes": out.get("notes") or []}
    if out.get("reason"):
        reply["reason"] = out["reason"]
    if enc.get("encounter_id"):
        reply["encounter"] = {"encounter_id": enc["encounter_id"], "status": enc.get("status"),
                              "codes": [c["code"] for c in result.get("codes") or [] if c.get("code")],
                              "em": (result.get("em") or {}).get("code")}
    return reply


def _work(s: integrations.Integrations, key: dict, mid: str, data: bytes, fmt: str | None) -> tuple[int, dict]:
    """Read the document and run the coding flow. Blocking; runs on a worker thread."""
    from .interop_api import code_document
    try:
        doc = interop.read(data, fmt)
    except interop.InteropError as e:
        reply = {"id": mid, "status": "rejected", "reason": str(e)}
        s.finish(mid, "rejected", reply)
        return 422, reply
    try:
        out = code_document(doc, FLOW, f"system:{key['name']}")
    except HTTPException as e:        # the flow is missing or invalid: this workspace's set-up, not the sender's fault
        s.finish(mid, "failed", reason=f"the coding flow could not run ({e.status_code})")
        return 503, {"id": mid, "status": "failed", "reason": "this workspace cannot code documents right now; send it again later"}
    except Exception as e:  # noqa: BLE001  recorded as failed so that a resend is done again; never the note in a log
        logger.error("inbound message %s failed: %s", mid, type(e).__name__)
        s.finish(mid, "failed", reason=f"unexpected error ({type(e).__name__})")
        return 500, {"id": mid, "status": "failed", "reason": "the document could not be processed; send it again later"}
    reply = _reply(mid, doc, out)
    s.finish(mid, out["status"], reply)
    return 200, reply


@router.post(integrations.DOOR)
async def documents(request: Request, format: str | None = None,
                    x_integration_key: str | None = Header(default=None)) -> JSONResponse:
    from .interop_api import FORMATS
    s, key = await run_in_threadpool(_door, x_integration_key)
    wait = _wait(key["id"], time.time())
    if wait > 0:
        raise HTTPException(429, f"more than {per_minute()} messages a minute from this key; slow down",
                            headers={"Retry-After": str(math.ceil(wait))})
    if format and format not in FORMATS:
        raise HTTPException(422, f"format must be one of {', '.join(sorted(FORMATS))}")
    data = await request.body()
    if len(data) > interop.MAX_BYTES:
        raise HTTPException(413, f"document is larger than {interop.MAX_BYTES // 1_000_000} MB")
    if not data.strip():
        raise HTTPException(422, "the body is empty: send the document itself as the body")
    row, mine = await run_in_threadpool(s.begin, key, data)
    if not mine:
        if row["reply"] is None:
            raise HTTPException(409, "the same message is still being worked on; send it again in a minute",
                                headers={"Retry-After": "30"})
        return JSONResponse({**row["reply"], "duplicate": True}, status_code=422 if row["status"] == "rejected" else 200)
    status, reply = await run_in_threadpool(_work, s, key, row["id"], data, format)
    return JSONResponse(reply, status_code=status)
