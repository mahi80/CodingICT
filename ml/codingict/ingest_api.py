"""POST /ingest/document?filename=&expect= : secure intake, layout, class, canonical record and route."""
from __future__ import annotations

import hashlib
import os
import threading
import time
from contextlib import contextmanager

from anyio import CapacityLimiter, to_thread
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


_READERS = None                  # made when first needed: the limiter belongs to the server's event loop
_SAME: dict[tuple[str, str], list] = {}      # (workspace, sha256) -> [its lock, how many hold it or wait for it]
_SAME_GUARD = threading.Lock()


def readers() -> int:
    """How many documents this server reads at the same time: CODINGICT_READERS, from 1 to 8, and 2 when it is not
    set. Reading a scan is the heaviest thing the server does (page images, OCR, a model), so the number is small:
    it bounds the memory and the processor time that uploads can take, from people and from other systems
    together."""
    try:
        n = int(os.environ.get("CODINGICT_READERS", "") or 2)
    except ValueError:
        n = 2
    return max(1, min(n, 8))


async def reading(fn, *args):
    """Run the blocking work of taking a file in on a worker thread and wait for it without holding the event
    loop, so the server goes on answering everything else. At most `readers()` such pieces of work run at once; the
    rest wait here, as tasks, and do not use up the worker threads every other endpoint shares."""
    global _READERS
    if _READERS is None:
        _READERS = CapacityLimiter(readers())
    return await to_thread.run_sync(fn, *args, limiter=_READERS)


@contextmanager
def one_at_a_time(root, data: bytes):
    """Hold this while a file is stored, read, recorded and filed. The same bytes arriving twice at once in one
    workspace then go one after the other: the second finds the stored original and the recorded reading, and is
    told the file is already in its case. Without it both would write the same temporary file, and both would
    record version 1 of the reading. Different files do not wait for each other here.

    It holds within one server process, which is how the API runs (one worker). The copy that waits has already
    been given one of the places for reading (`reading`), and keeps it while it waits."""
    mark = (str(root), hashlib.sha256(data).hexdigest())
    with _SAME_GUARD:
        entry = _SAME.setdefault(mark, [threading.Lock(), 0])
        entry[1] += 1
    try:
        with entry[0]:
            yield
    finally:
        with _SAME_GUARD:
            entry[1] -= 1
            if not entry[1]:
                del _SAME[mark]


def _take_in(data: bytes, filename: str, actor: str, expect: str | None, engine: str, assemble: bool,
             target: str | None = None, confirm: bool = False, ask: bool = False) -> dict:
    """A person's upload: refuse what was erased, check and read the file, record the reading, and file it in its
    patient's case when asked. Blocking, and a scan can take a minute to read, so it runs on a worker thread."""
    from .api import ws
    root = ws().root
    with one_at_a_time(root, data):
        refuse_erased(data)
        out = process(data, filename, store_root=root, expect=expect, engine=engine)
        ext = extractions().record(out, filename, actor)
        out["extraction"] = {"sha256": ext["sha256"], "version": ext["version"], "id": ext["id"]}
        if assemble:
            out["assembly"] = _assemble(out, filename, target=target, confirm=confirm, ask=ask, actor=actor)
            if out["assembly"]["needs_person"]:
                out["route"] = "human_review"
                out["reasons"] = out["reasons"] + out["assembly"]["reasons"]
    return out


@router.post("/document")
async def document(request: Request, filename: str = "", expect: str | None = None, engine: str = "auto",
                   assemble: bool = False, case_id: str | None = None, confirm: bool = False, ask: bool = False,
                   x_file_name: str | None = Header(default=None)) -> dict:
    """The file is the body. Its name comes in the X-File-Name header, percent-encoded, so that it is in no address
    and no request log; `?filename=` is still read for callers that send it there.

    With assemble: `case_id` files it in that case (the uploader chose it; a file naming another patient waits for
    `confirm=true`); `ask=true` files it only on an ABHA or hospital-ID match and otherwise returns the likely cases
    for the uploader to choose (POST /ingest/cases/{cid}/documents, or /ingest/cases/new).

    The file is read on a worker thread (`reading`), never on the event loop: while a scan is being read the server
    answers everything else."""
    from .intake import upload_name
    data = await request.body()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "file too large")
    try:
        filename = upload_name(x_file_name, filename)
    except IntakeError as e:
        raise HTTPException(422, str(e)) from None
    actor = (request.headers.get("x-user-email") or "local-user").lower()
    try:
        from functools import partial
        return await reading(partial(_take_in, target=case_id, confirm=confirm, ask=ask),
                             data, filename, actor, expect, engine, assemble)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None
    except Erased as e:
        raise HTTPException(409, str(e)) from None
    except Rejected as e:
        raise HTTPException(422, str(e))
    except IntakeError as e:
        raise HTTPException(422, str(e))
    except LLMError as e:
        raise HTTPException(503, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


@router.post("/bundle")
async def bundle(request: Request, engine: str = "auto", x_file_name: str | None = Header(default=None)) -> dict:
    """One patient's documents as one zip (ingest/bundle.py). Each file is read like a single upload, one after
    another; all of this patient's files go into one case; the answer is per file plus one data-quality report."""
    from .ingest.bundle import MAX_BUNDLE_BYTES, BundleError, unpack
    from .intake import upload_name
    data = await request.body()
    if len(data) > MAX_BUNDLE_BYTES:
        raise HTTPException(413, f"The zip is larger than {MAX_BUNDLE_BYTES // (1024 * 1024)} MB.")
    try:
        zipname = upload_name(x_file_name, "")
        files, skipped = unpack(data)
    except (BundleError, IntakeError) as e:
        raise HTTPException(422, str(e)) from None
    actor = (request.headers.get("x-user-email") or "local-user").lower()
    read: list[tuple[str, dict]] = []
    entries: list[dict] = []
    for name, body in files:
        try:
            read.append((name, await reading(_take_in, body, name, actor, None, engine, False)))
        except (Erased, Rejected, IntakeError, ValueError) as e:
            entries.append({"name": name, "refused": str(e)})
        except LLMError as e:
            entries.append({"name": name, "refused": f"the reading service is unavailable ({e})"})
    return await reading(_file_bundle, zipname, read, entries, skipped)


def _file_bundle(zipname: str, read: list[tuple[str, dict]], entries: list[dict], skipped: list[dict]) -> dict:
    """Decide the bundle's patient, file every document, and write the report. Blocking (database): worker thread."""
    from .case_registry import attach_intake
    from .ingest.assemble import identity
    from .ingest.bundle import _known, bundle_identity, differs, report
    idents = {name: identity(out["text"]) for name, out in read}
    patient = bundle_identity(list(idents.values()))
    cases = _cases()
    case_id = None
    for name, out in read:
        own = idents[name]
        doc = {"sha256": out["file"]["sha256"], "filename": name, "type": out["class"]["label"], "pages": None,
               "bundle": zipname or "bundle.zip"}
        other = differs(own, patient)
        e = {"name": name, "type": out["class"]["label"], "reasons": out["reasons"], "text": out["text"],
             "bill": (out.get("record") or {}).get("bill"), "sha256": out["file"]["sha256"]}
        if other:
            r = cases.attach(doc, own)
            e["other_patient"] = other
        else:
            ident = {**patient, **{k: v for k, v in own.items() if v}}
            if case_id is None:
                r = cases.attach(doc, ident if _known(ident) else own)
                case_id = r["case"]["id"]
            else:
                r = cases.attach_to(case_id, doc, ident, "same patient bundle")
            e["no_identity"] = not _known(own)
        e.update(case_id=r["case"]["id"], duplicate=r["duplicate"], how=r["how"])
        if r.get("new"):
            e["canonical_case_id"] = attach_intake(r["case"]["id"], own if other else patient, "intake")
        entries.append(e)
    rep = report(entries, skipped, patient)
    order = {n: i for i, (n, _) in enumerate(read)}
    files = sorted(({k: v for k, v in e.items() if k not in ("text", "bill")} for e in entries),
                   key=lambda e: order.get(e["name"], len(order)))
    return {"bundle": zipname or "bundle.zip", "case_id": case_id, "patient": {k: patient.get(k) for k in
            ("name", "hospital_id", "abha", "admission")}, "files": files, "skipped": skipped, "report": rep}


def _cases():
    from .api import ws
    from .ingest.assemble import Cases
    return Cases(ws().root / "cases.sqlite")


def _case_ident(c: dict) -> dict:
    return {"name": c.get("patient"), "name_key": c.get("name_key"), "hospital_id": c.get("hospital_id"),
            "abha": c.get("abha"), "admission": c.get("admission")}


def _public(ident: dict) -> dict:
    return {k: ident.get(k) for k in ("name", "hospital_id", "abha", "admission")}


def _file_into(out: dict, filename: str, target: str, confirm: bool, actor: str) -> dict:
    """The uploader named the case. A file that reads as another patient's is held until they confirm."""
    from .ingest.assemble import identity
    from .ingest.bundle import differs
    cases = _cases()
    case = cases.get(target)                                  # LookupError -> 404
    own = identity(out["text"])
    doc = {"sha256": out["file"]["sha256"], "filename": filename or "upload", "type": out["class"]["label"], "pages": None}
    other = differs(own, _case_ident(case))
    if other and not confirm:
        return {"needs_confirm": True, "case_id": target, "patient": case.get("patient"), "conflict": other,
                "document": doc, "identity": _public(own), "segments": [], "needs_person": True,
                "reasons": [f"this file names {other}; confirm before adding it to {case.get('patient') or target}"]}
    how = f"added to this case by {actor}" + (f", although it names {other}" if other else "")
    r = cases.attach_to(target, doc, own, how)
    if other and not r["duplicate"]:
        c = cases.get(target)
        c["flags"].append(f"{doc['filename']}: names {other}; added by {actor} after a warning. Check before coding.")
        with cases.lock, cases.db.transaction() as tx:
            cases._save(c, tx)
    reasons = [f"this file is already in case {r['case']['id']}; it was not added again"] if r["duplicate"] else []
    return {"segments": [{"case_id": r["case"]["id"], "patient": r["case"].get("patient"), "pages": [1], "how": r["how"],
                          "duplicate": r["duplicate"], "conflict": bool(other), "new": False}],
            "reasons": reasons, "needs_person": bool(reasons or other)}


def _assemble(out: dict, filename: str, sender: str | None = None, target: str | None = None, confirm: bool = False,
              ask: bool = False, actor: str = "intake") -> dict:
    """Attach each patient's pages to the right case; one upload can hold several patients. `sender` is the system
    that posted the file (inbound_api.py): it is kept with the document, and it is the actor in the case registry.
    `target` and `ask` are for a person uploading on the Cases page (see `document`)."""
    from .ingest.assemble import identity, page_texts, split
    if target:
        return _file_into(out, filename, target, confirm, actor)
    pages = page_texts(out["text"], out["layout"]["blocks"])
    segs = split(pages) if len(pages) > 1 else [{"pages": [1], "identity": identity(out["text"])}]
    cases = _cases()
    if ask and len(segs) == 1 and not cases.strong_match(segs[0]["identity"]):
        ident = segs[0]["identity"]
        doc = {"sha256": out["file"]["sha256"], "filename": filename or "upload", "type": out["class"]["label"]}
        known = ident.get("name") or ident.get("hospital_id") or ident.get("abha")
        return {"needs_choice": True, "document": doc, "identity": _public(ident), "suggestions": cases.suggest(ident),
                "segments": [], "needs_person": True,
                "reasons": [("this file names " + ", ".join(v for v in (ident.get("name"), ident.get("hospital_id")) if v)
                             + " but no case has that hospital ID or ABHA number") if known else
                            "no patient name or ID could be read in this file", "choose the patient it belongs to"]}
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


class FileDoc(BaseModel):
    sha256: str = Field(min_length=64, max_length=64, pattern="^[0-9a-f]{64}$")
    confirm: bool = False


def _held(sha256: str) -> tuple[dict, dict]:
    """The document as it was read and recorded at upload (doc fields, identity); refuses an unknown or erased one."""
    from .ingest.assemble import identity
    try:
        ext = extractions().summary(sha256)
    except LookupError:
        raise HTTPException(404, "no document with that fingerprint was uploaded here") from None
    if ext.get("erased") or not ext.get("current"):
        raise HTTPException(409, "that document was erased from this workspace")
    cur = ext["current"]
    doc = {"sha256": sha256, "filename": cur.get("filename") or "upload", "type": (cur.get("class") or {}).get("label"),
           "pages": None}
    return doc, identity(cur.get("text") or "")


@router.post("/cases/{cid}/documents")
def case_add(cid: str, body: FileDoc, x_user_email: str | None = Header(default=None)) -> dict:
    """File an uploaded document in this case: the uploader's choice, recorded as theirs."""
    from .ingest.bundle import differs
    actor = (x_user_email or "local-user").lower()
    doc, own = _held(body.sha256)
    cases = _cases()
    try:
        case = cases.get(cid)
    except LookupError as e:
        raise HTTPException(404, str(e)) from None
    other = differs(own, _case_ident(case))
    if other and not body.confirm:
        raise HTTPException(409, f"This file names {other}. Confirm to add it to {case.get('patient') or cid} anyway.")
    r = cases.attach_to(cid, doc, own, f"chosen by {actor}" + (f", although it names {other}" if other else ""))
    if other and not r["duplicate"]:
        c = cases.get(cid)
        c["flags"].append(f"{doc['filename']}: names {other}; filed here by {actor} after a warning. Check before coding.")
        with cases.lock, cases.db.transaction() as tx:
            cases._save(c, tx)
    return {"case_id": r["case"]["id"], "duplicate": r["duplicate"], "how": r["how"]}


@router.post("/cases/new")
def case_new(body: FileDoc, x_user_email: str | None = Header(default=None)) -> dict:
    """Open a new case for an uploaded document: the uploader says it is a patient with no case yet."""
    actor = (x_user_email or "local-user").lower()
    doc, own = _held(body.sha256)
    r = _cases().open_new(doc, own, f"new case opened by {actor}")
    if r["new"]:
        from .case_registry import attach_intake
        attach_intake(r["case"]["id"], own, actor)
    return {"case_id": r["case"]["id"], "duplicate": r["duplicate"], "how": r["how"]}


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
