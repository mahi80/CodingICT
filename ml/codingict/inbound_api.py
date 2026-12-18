"""The door other systems send documents and files through.

POST /inbound/documents   body: one FHIR R4, HL7 v2 or C-CDA document, as it is
POST /inbound/files       body: one scan or file (PDF, image, Word, text), as it is
                          header x-file-name: its name, percent-encoded (optional)
both                      header x-integration-key: a key made on the Connections page (see integrations.py)

The web service puts these at https://<site>/inbound/... and passes on `Authorization: Bearer <key>`; the API itself
is not on the internet. The key is the only credential: there is no signed-in person, so the key decides the
workspace. A document goes through the workspace's coding flow like any note. A file goes through the same checks
and reading as an upload on the Cases page and is filed in its patient's case; it is not coded. The reply says what
was read and what was done, without the text.

  200  documents: {"id", "status": "coded" | "route_to_person", ...}   "route_to_person": a coder must pick it up
       files:     {"id", "status": "filed" | "route_to_person", ...}   "route_to_person": filed, and a person must check
  401  no key, a revoked key, or one this server never made   (one message for all three)
  409  the same bytes are still being worked on               (Retry-After)
  413  larger than 2 MB (a document) or 12 MB (a file)
  422  not something this address reads; sending the same thing again gets the same answer
  429  too many messages a minute from this key               (Retry-After)
  503  the workspace cannot code or read right now; resend later

The same bytes sent again with the same key get the first reply again, with "duplicate": true, whichever of the two
addresses they come to. Nothing is coded or filed twice. What was refused (422) is read again when it is sent again.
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
NAME_MAX = 200                                   # characters of a file's name
MESSAGE = {"hl7v2": "an HL7 v2 message", "fhir": "a FHIR resource (or other JSON)", "ccda": "a C-CDA document"}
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
        reply = {"id": mid, "status": "rejected", "reason": str(e) + _file_hint(data)}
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


def _file_hint(data: bytes) -> str:
    """For a refusal at the documents address: where the body belongs when it is plainly a file."""
    from .ingest.secure import ALLOWED
    from .intake import IntakeError, sniff
    try:
        kind = sniff(data)
    except IntakeError:
        return ""
    if kind in ALLOWED and kind != "txt":
        return f"; this is a {kind.upper()} file: post files to {integrations.FILE_DOOR}"
    return ""


def file_name(raw: str | None) -> str:
    """A file's name as the sender gave it, made fit to keep and to show: percent-decoded, the last part of any path,
    no control characters. Empty when none was given. It is checked against the content and shown to people; it is
    never used as a path."""
    from urllib.parse import unquote
    name = unquote(raw or "", errors="replace").replace("\\", "/").rsplit("/", 1)[-1]
    name = " ".join("".join(ch if ch.isprintable() else " " for ch in name).split())
    if len(name) > NAME_MAX:
        raise HTTPException(422, f"the file name is longer than {NAME_MAX} characters")
    return name


def _file_reply(mid: str, name: str, out: dict, filed: dict) -> dict:
    """What the sender is told about a file: what it was, where it was filed, and why a person must look, if so.
    No text from the file and no patient's name."""
    cases = [{"case_id": seg["case_id"], "pages": seg["pages"], "matched_by": seg["how"], "new": seg["new"],
              "duplicate": seg["duplicate"]} for seg in filed["segments"]]
    person = out["route"] != "auto" or filed["needs_person"]
    return {"id": mid, "status": "route_to_person" if person else "filed", "format": out["file"]["kind"],
            "document_type": out["class"]["label"], "source_ref": name or None,
            "file": {k: out["file"][k] for k in ("sha256", "bytes", "malware_scan")},
            "pages": sum(len(c["pages"]) for c in cases), "cases": cases, "reasons": out["reasons"] + filed["reasons"]}


def _file_work(s: integrations.Integrations, key: dict, mid: str, data: bytes, name: str) -> tuple[int, dict]:
    """Check the file, read it and file it in its patient's case, as an upload on the Cases page is. Blocking; runs
    on a worker thread."""
    from .api import ws
    from .ingest import Rejected, process
    from .ingest_api import Erased, _assemble, extractions, refuse_erased
    from .intake import IntakeError, IntakeUnavailable
    from .llm import LLMError

    def refuse(reason: str) -> tuple[int, dict]:
        reply = {"id": mid, "status": "rejected", "reason": reason, "source_ref": name or None}
        s.finish(mid, "rejected", reply)
        return 422, reply

    def later(reason: str, tell: str | None = None, status: int = 503) -> tuple[int, dict]:
        """Recorded as failed, so a resend is done again. `tell` is what the sender is told when the reason itself is
        not for them."""
        s.finish(mid, "failed", reason=reason)
        return status, {"id": mid, "status": "failed", "reason": tell or reason}

    sender = f"system:{key['name']}"
    unreadable = "the file could not be read right now; send it again later"

    try:
        message = interop.detect(data)
    except interop.InteropError:
        message = None
    if message:      # filed as a text file it would sit in a case and never be coded
        return refuse(f"this is {MESSAGE[message]}, not a file: post it to {integrations.DOOR}")
    try:
        refuse_erased(data)               # a system that sends its files again must not undo an erasure
        out = process(data, name, store_root=ws().root)
        extractions().record(out, name, sender)
        filed = _assemble(out, name, sender)
    except IntakeUnavailable as e:        # the server's shortcoming, not the file's; its sentence says which
        return later(str(e))
    except (Erased, Rejected, IntakeError) as e:      # worded for whoever sent the file: what is wrong with it
        return refuse(str(e))
    except LLMError:
        return later("the reading engine is not available", unreadable)
    except Exception as e:  # noqa: BLE001  never the file's text in a log or in a reply
        logger.error("inbound file %s failed: %s", mid, type(e).__name__)
        return later(f"unexpected error ({type(e).__name__})", unreadable, 500)
    reply = _file_reply(mid, name, out, filed)
    s.finish(mid, reply["status"], reply)
    return 200, reply


async def _arrive(request: Request, token: str | None, limit: int, too_large: str, empty: str):
    """The steps both addresses share before anything is read: the key, the pace, the size. Returns the store, the
    key and the body."""
    s, key = await run_in_threadpool(_door, token)
    wait = _wait(key["id"], time.time())
    if wait > 0:
        raise HTTPException(429, f"more than {per_minute()} messages a minute from this key; slow down",
                            headers={"Retry-After": str(math.ceil(wait))})
    data = await request.body()
    if len(data) > limit:
        raise HTTPException(413, too_large)
    if not data.strip():
        raise HTTPException(422, empty)
    return s, key, data


async def _once(s: integrations.Integrations, key: dict, data: bytes, work, *args) -> JSONResponse:
    """Do the work unless these bytes came with this key before: then the first reply again, or a request to wait."""
    row, mine = await run_in_threadpool(s.begin, key, data)
    if not mine:
        if row["reply"] is None:
            raise HTTPException(409, "the same message is still being worked on; send it again in a minute",
                                headers={"Retry-After": "30"})
        return JSONResponse({**row["reply"], "duplicate": True})
    status, reply = await run_in_threadpool(work, s, key, row["id"], data, *args)
    return JSONResponse(reply, status_code=status)


@router.post(integrations.DOOR)
async def documents(request: Request, format: str | None = None,
                    x_integration_key: str | None = Header(default=None)) -> JSONResponse:
    from .interop_api import FORMATS
    if format and format not in FORMATS:
        raise HTTPException(422, f"format must be one of {', '.join(sorted(FORMATS))}")
    s, key, data = await _arrive(request, x_integration_key, interop.MAX_BYTES,
                                 f"document is larger than {interop.MAX_BYTES // 1_000_000} MB",
                                 "the body is empty: send the document itself as the body")
    return await _once(s, key, data, _work, format)


@router.post(integrations.FILE_DOOR)
async def files(request: Request, x_integration_key: str | None = Header(default=None),
                x_file_name: str | None = Header(default=None)) -> JSONResponse:
    from .intake import MAX_BYTES
    s, key, data = await _arrive(request, x_integration_key, MAX_BYTES,
                                 f"file is larger than {MAX_BYTES // (1024 * 1024)} MB",
                                 "the body is empty: send the file itself as the body")
    return await _once(s, key, data, _file_work, file_name(x_file_name))
