"""FastAPI backend for CodingICT.

    uvicorn codingict.api:app --port 8000

Areas:
  /palette, /flows ...      drag-and-drop flow builder (flows compile to LangGraph graphs)
  /encounters ...           run a note through a flow, review queue, resume paused threads
  /datasets, /train, /jobs  upload labeled data and train a model version
  /models, /report          trained model versions and their evaluation reports
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from .codes import EM_LEVELS, ICD10
from .data import parse_records, to_encounters
from .edits import catalog as edits_catalog, evaluate as evaluate_edits
from .flow import REVIEW_REASONS, FlowError, palette, validate_flow
from .graph import UNSET, Workspace, slug
from .assistant_api import router as assistant_router
from .query_api import router as query_router
from .stp_api import router as stp_router
from .codeset_api import router as codeset_router
from .e2e_api import router as e2e_router
from .validate_api import router as validate_router
from .outbox_api import router as outbox_router
from .releases_api import router as releases_router
from .assurance_api import router as assurance_router
from .ingest_api import router as ingest_router
from .demo_api import router as demo_router
from .connections_api import router as connections_router
from .preflight_api import router as preflight_router
from .tpa_api import router as tpa_router
from .market_api import router as market_router
from .rcm_api import router as rcm_router
from .qa_api import router as qa_router
from .tenants_api import router as tenants_router
from .cases_api import router as case_router
from .intelligence_api import router as intelligence_router
from .policies_api import router as policy_registry_router
from .inbound_api import router as inbound_router
from .interop_api import router as interop_router
from .customer_config_api import router as customer_config_router
from . import access_log, flow_versions, refdata
from . import identity_guard
from . import memberships
from . import ladder as ladder_mod
from . import market as market_mod
from .once import built_once
from . import tenant as tenancy
from .flow_versions_api import router as flow_versions_router
from .intake_api import router as intake_router
from .refdata_api import router as refdata_router
from .llm import LLMSettings, draft_query
from .users import UserStore, permissions_for

ARTIFACTS = Path(os.environ.get("CODINGICT_ARTIFACTS", Path(__file__).resolve().parents[2] / "artifacts"))
DEFAULT_MODEL = os.environ.get("CODINGICT_MODEL", "synthetic-v1")
BACKEND_TOKEN = os.environ.get("BACKEND_TOKEN", "")
logger = logging.getLogger("codingict.api")
identity_guard.check_startup()  # production never runs with the local-development identity shortcuts
AUTOLEARN_EVERY = int(os.environ.get("CODINGICT_AUTOLEARN_EVERY", "0") or 0)

app = FastAPI(title="CodingICT", version="0.2.0",
              description="Autonomous outpatient coding flows: transformer concepts, guideline rules, "
                          "gradient-boosted routing and human review, orchestrated with LangGraph.")
if not BACKEND_TOKEN:
    # Local development only: with BACKEND_TOKEN set, the API is reachable only through the
    # authenticated Next.js proxy, so cross-origin browser access is not needed.
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


app.include_router(intake_router)
app.include_router(assistant_router)
app.include_router(refdata_router)
app.include_router(flow_versions_router)
app.include_router(query_router)
app.include_router(stp_router)
app.include_router(codeset_router)
app.include_router(e2e_router)
app.include_router(validate_router)
app.include_router(outbox_router)
app.include_router(releases_router)
app.include_router(assurance_router)
app.include_router(ingest_router)
app.include_router(demo_router)
app.include_router(preflight_router)
app.include_router(connections_router)
app.include_router(tpa_router)
app.include_router(market_router)
app.include_router(rcm_router)
app.include_router(qa_router)
app.include_router(tenants_router)
app.include_router(case_router)
app.include_router(intelligence_router)
app.include_router(policy_registry_router)
app.include_router(interop_router)
app.include_router(inbound_router)
app.include_router(customer_config_router)


def _permission_for(method: str, path: str) -> str | None:
    """Permission needed for a request; None means public once the backend token is valid."""
    if path in ("/health", "/auth/users/login"):
        return None
    if path.startswith("/inbound/"):
        return None                   # no person is signed in: the sending system's own key is checked by the handler
    if path.startswith("/connections") and method != "GET":
        return "admin:tenant"         # making and revoking the keys of sending systems
    if path.startswith("/auth/users/") and method == "GET":
        return None
    if path.startswith("/auth/users/") and path.endswith("/role"):
        return "roles:write"
    if path == "/auth/users" or path == "/auth/pending-count" or path.startswith("/auth/users/"):
        return "users:approve"
    if path.startswith("/platform/"):
        return "admin:platform"
    if path.startswith(("/policy-registry", "/policies/registry")):
        return "admin:tenant"
    if path.startswith("/customer-config") and method != "GET":
        return "admin:tenant"         # reads of drafts and the review trail are gated in the handlers
    if method == "GET":
        return "read"
    if path.startswith("/flows"):
        return "admin:tenant" if method == "DELETE" else "flows:edit"
    if path.startswith(("/datasets", "/train", "/autolearn", "/conformal")) or path == "/case/backfill" or (
            path.startswith("/ingest/extractions/") and path.endswith(("/erase", "/sweep"))) or path == "/ingest/extractions/sweep":
        return "admin:tenant"
    if path.startswith("/encounters/") and path.endswith("/review"):
        return "review:write"
    if path.startswith(("/intelligence/tools/", "/intelligence/check/")):
        return "read"                 # each tool then checks its own permission in the executor
    if path.startswith("/qa/items/") and path.endswith("/audit"):
        return "read"                 # auditors hold read only; the endpoint itself checks for an audit role
    if path.endswith("/query/answer"):
        return "review:write"
    if (path.startswith("/tpa/claims/") and path.endswith(("/approve", "/deny", "/settle", "/pay", "/assign", "/pass-up", "/send-back", "/instruct-payment", "/confirm-payment", "/fail-payment", "/appeal-decision", "/close-investigation"))) or path == "/tpa/reconcile" or (path.startswith("/rcm/claims/") and path.endswith(("/close", "/appeal", "/write-off/approve", "/write-off/reject"))):
        return "review:write"
    return "encounters:write"


@app.middleware("http")
async def require_backend_token(request: Request, call_next):
    """When BACKEND_TOKEN is set, every call except /health must carry it.

    Only the Next.js server knows the token, and it forwards a request only for a signed-in,
    approved user, so the API never trusts a browser directly. The user's role decides what the
    request may do; local development (no BACKEND_TOKEN) has no sign-in and skips role checks."""
    if BACKEND_TOKEN:
        if request.url.path != "/health" and not identity_guard.token_ok(request.headers.get("x-backend-token"), [BACKEND_TOKEN, *identity_guard.tokens()[1:]]):
            return JSONResponse({"detail": "missing or invalid backend token"}, status_code=401)
        permission = _permission_for(request.method, request.url.path)
        if permission is not None:
            try:
                _permission_gate(request.headers.get("x-user-email"), permission)
                _physician_gate(request.headers.get("x-user-email"), permission, request.url.path)
            except HTTPException as e:
                return JSONResponse({"detail": e.detail}, status_code=e.status_code)
    if request.url.path.startswith("/inbound/"):
        # A sending system has no email. Its key names its workspace; the handler then checks the key there.
        from .inbound_api import REFUSED, workspace_named
        named = workspace_named(request.headers.get("x-integration-key"), ARTIFACTS)
        if named is None:
            return JSONResponse({"detail": REFUSED}, status_code=401)
        if tenancy.enabled():
            tenancy.current.set(named)
    elif tenancy.enabled():
        email = request.headers.get("x-user-email")
        if memberships.source() == "membership":  # a verified assignment, never the email domain
            from .tenants_api import directory
            t = directory().tenant_of(email)
            if t is None and email and not request.url.path.startswith(("/health", "/auth/", "/platform/")):
                return JSONResponse({"detail": "your account is not assigned to an organisation yet; ask a platform admin"},
                                    status_code=403)
        else:
            t = tenancy.from_email(email)
        if t is None and not request.url.path.startswith(("/health", "/auth/", "/platform/")):
            return JSONResponse({"detail": "multi-tenant mode needs a signed-in user"}, status_code=401)
        tenancy.current.set(t)
    refusal = _market_refusal(request.url.path)
    if refusal:
        return JSONResponse({"detail": refusal}, status_code=403)
    response = await call_next(request)
    if access_log.subject(request.method, request.url.path):
        try:  # who saw which patient's data, in this tenant's own log
            access_log.record(ws().root, request.method, request.url.path, request.headers.get("x-user-email"),
                              response.status_code)
        except Exception as e:  # noqa: BLE001 - never fail the read; say so loudly instead
            logger.error("access log write failed for %s: %s", request.url.path, type(e).__name__)
    return response


def _market_refusal(path: str) -> str | None:
    """US claim endpoints for US organisations, the India desk for Indian ones; both when no market is chosen."""
    if not path.startswith(tuple(market_mod.MARKET_ONLY)):
        return None
    try:
        return market_mod.blocks(ws().root, path)
    except Exception:  # a broken setting must not open the other market, nor take the API down: refuse
        return "the market setting could not be read; ask an admin to set it again"


# A workspace is built on first use. The cache alone lets two requests that arrive together each build one: the second
# then reads the list of seeded flows while the first is writing it, or finds the database locked (once.py). And one
# workspace at a time, whichever they are: on PostgreSQL each of them creates the same tables.
_WORKSPACES = threading.RLock()


@built_once(together=_WORKSPACES)
@lru_cache(maxsize=1)
def _shared_ws() -> Workspace:
    return Workspace(ARTIFACTS, DEFAULT_MODEL)


@built_once(together=_WORKSPACES)
@lru_cache(maxsize=64)
def _tenant_ws(tenant: str) -> Workspace:
    return Workspace(tenancy.root_for(ARTIFACTS, tenant), DEFAULT_MODEL, tenant=tenant)


def ws() -> Workspace:
    t = tenancy.current.get()
    return _tenant_ws(t) if t and tenancy.enabled() else _shared_ws()


ws.cache_clear = lambda: (_shared_ws.cache_clear(), _tenant_ws.cache_clear())  # type: ignore[attr-defined]


def _guard(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e)) from e
    except FlowError as e:
        raise HTTPException(422, {"message": str(e), "problems": e.errors}) from e
    except KeyError as e:
        raise HTTPException(404, f"unknown id {e}") from e
    except ladder_mod.Refused as e:   # the person may not do this to this case as it waits now (review ladder)
        raise HTTPException(403, str(e)) from e
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


# --------------------------------------------------------------------------- basics
@app.get("/health")
def health() -> dict:
    return {"ok": True, "models": [m["name"] for m in ws().models()], "default_model": DEFAULT_MODEL}


@app.get("/catalog")
def catalog() -> dict:
    return {"icd10": [{"code": c.code, "title": c.title, "category": c.category} for c in ICD10.values()],
            "em": [{"code": k, "title": v} for k, v in EM_LEVELS.items()]}


# --------------------------------------------------------------------------- models / reports
@app.get("/models")
def models() -> list[dict]:
    return ws().models()


def _model_file(model: str | None, name: str):
    d = _guard(ws().model_dir, model or DEFAULT_MODEL)
    p = d / name
    if not p.exists():
        raise HTTPException(404, f"{name} not found for model {model}")
    return json.loads(p.read_text())


@app.get("/report")
def report(model: str | None = None) -> dict:
    return _model_file(model, "report.json")


@app.get("/samples")
def samples(model: str | None = None) -> list[dict]:
    return _model_file(model, "samples.json")


# --------------------------------------------------------------------------- flows
class FlowBody(BaseModel):
    id: str | None = None
    name: str
    description: str = ""
    settings: dict = Field(default_factory=dict)
    nodes: list[dict]
    edges: list[dict]


@app.get("/palette")
def get_palette() -> list[dict]:
    return palette()


@app.get("/flows")
def flows() -> list[dict]:
    return ws().flows()


@app.get("/flows/{fid}")
def get_flow(fid: str) -> dict:
    flow = _guard(ws().get_flow, fid)
    return {"flow": flow, "problems": validate_flow(flow)}


@app.put("/flows/{fid}")
def put_flow(fid: str, body: FlowBody) -> dict:
    data = body.model_dump()
    data["id"] = fid
    prev = ws().flows_dir / f"{slug(fid)}.json"
    flow_versions.snapshot(ws().flows_dir, slug(fid), prev.read_text() if prev.exists() else None)
    return ws().save_flow(data)


@app.post("/flows")
def create_flow(body: FlowBody) -> dict:
    data = body.model_dump()
    data["id"] = slug(body.id or body.name)
    if (ws().flows_dir / f"{data['id']}.json").exists():
        data["id"] = f"{data['id']}-{uuid.uuid4().hex[:4]}"
    return ws().save_flow(data)


@app.delete("/flows/{fid}")
def delete_flow(fid: str, x_user_email: str | None = Header(default=None)) -> dict:
    _admin_gate(x_user_email)
    ws().delete_flow(fid)
    return {"deleted": fid}


@app.post("/flows/validate")
def validate(body: FlowBody) -> dict:
    return {"problems": validate_flow(body.model_dump())}


@app.get("/flows/{fid}/mermaid")
def flow_mermaid(fid: str) -> dict:
    return {"mermaid": _guard(ws().mermaid, fid)}


# --------------------------------------------------------------------------- encounters
class RunRequest(BaseModel):
    text: str = Field(min_length=20, max_length=50000)
    flow_id: str = "autonomous-coding"
    payer: str | None = Field(default=None, max_length=40)
    date_of_service: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    charge: float | None = Field(default=None, ge=0, le=1_000_000_000, allow_inf_nan=False)


CodeStr = Annotated[str, StringConstraints(pattern=r"^[A-Z][0-9][0-9A-Z](\.[0-9A-Z]{1,4})?$")]
QUEUE_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,39}$"


class ReviewRequest(BaseModel):
    action: str = Field(pattern="^(approve|edit|reject|escalate|return)$")
    reason: str | None = Field(default=None, max_length=40)
    to_queue: str | None = Field(default=None, pattern=QUEUE_PATTERN)
    codes: list[CodeStr] | None = Field(default=None, max_length=40)
    em: str | None = Field(default=None, pattern=r"^992(0[2-5]|1[2-5])$")
    note: str | None = Field(default=None, max_length=2000)

    @field_validator("reason")
    @classmethod
    def _known_reason(cls, v: str | None) -> str | None:
        if v is not None and v not in REVIEW_REASONS:
            raise ValueError(f"reason must be one of {sorted(REVIEW_REASONS)}")
        return v

    @field_validator("codes")
    @classmethod
    def _unique_codes(cls, v: list[str] | None) -> list[str] | None:
        if v is not None and len(set(v)) != len(v):
            raise ValueError("codes must not contain duplicates")
        return v

    @model_validator(mode="after")
    def _per_action(self) -> "ReviewRequest":
        if self.action == "edit":
            if not self.codes:
                raise ValueError("action=edit requires at least one code")
            if not self.reason:
                raise ValueError("action=edit requires a reason")
        else:
            if (self.codes is not None or self.em is not None
                    or "codes" in self.model_fields_set or "em" in self.model_fields_set):
                raise ValueError("codes and em can only be sent with action=edit")
        if self.to_queue is not None and self.action != "escalate":
            raise ValueError("to_queue only applies to action=escalate")
        if self.action == "reject" and not (self.note or "").strip():
            raise ValueError("action=reject requires a note saying what needs clarifying")
        if self.action == "return" and not (self.note or "").strip():
            raise ValueError("action=return requires a note: the answer, or why the case is sent back")
        return self


@app.post("/encounters")
def run_encounter(req: RunRequest, x_user_email: str | None = Header(default=None)) -> dict:
    t = time.perf_counter()
    out = _guard(ws().submit, req.text, req.flow_id, None, x_user_email, req.payer, req.date_of_service, req.charge)
    from .case_registry import attach_encounter
    if out.get("encounter_id"):
        out["case_id"] = attach_encounter(ws(), out["encounter_id"], x_user_email, req.payer, req.date_of_service)
    out["latency_ms"] = round((time.perf_counter() - t) * 1000, 1)
    return out


@app.get("/encounters")
def list_encounters(status: str | None = None, queue: str | None = None, limit: int = 200) -> dict:
    return {"items": ws().encounters(status, queue, limit), "stats": ws().stats()}


@app.get("/encounters/{eid}")
def get_encounter(eid: str) -> dict:
    v = _guard(ws().view, eid)
    if v is None:
        raise HTTPException(404, "unknown encounter")
    return v


@app.get("/graph/code/{code}")
def graph_code(code: str) -> dict:
    """Where a code sits in the ICD-10-CM tree: ancestors, children and any Excludes/Code-first notes."""
    from . import kgraph
    return kgraph.neighbourhood(kgraph.icd_graph(), code.upper())


@app.get("/graph/reconcile")
def graph_reconcile() -> dict:
    from . import kgraph
    return kgraph.reconcile(kgraph.icd_graph(), refdata.icd10cm()[1])


@app.get("/encounters/{eid}/graph")
def encounter_graph(eid: str) -> dict:
    from . import kgraph
    v = _guard(ws().view, eid)
    if v is None:
        raise HTTPException(404, "unknown encounter")
    return kgraph.evidence_graph(v)


@app.get("/retrieve")
def retrieve_codes(q: str, k: int = 8, billable_only: bool = True) -> dict:
    """Find candidate ICD-10-CM codes for free text, with each hit's parent and sibling codes from the graph."""
    from . import retrieval
    return {"query": q, "items": retrieval.retrieve(q, max(1, min(k, 25)), billable_only)}


def _final_claim(eid: str) -> dict:
    v = _guard(ws().view, eid)
    if v is None:
        raise HTTPException(404, "unknown encounter")
    if not v.get("claim"):
        raise HTTPException(409, "This encounter has no finalized claim yet. Approve it in the review queue first.")
    return v["claim"]


@app.get("/encounters/{eid}/claim/fhir")
def claim_fhir(eid: str) -> dict:
    from . import claimout
    return claimout.to_fhir(_final_claim(eid))


@app.get("/encounters/{eid}/claim/x12")
def claim_x12(eid: str) -> dict:
    from . import claimout
    return claimout.to_x12_837p(_final_claim(eid))


@app.get("/eligibility")
def eligibility(policy_no: str, payer: str) -> dict:
    from .bill import check_eligibility
    return check_eligibility(policy_no, payer)


@app.get("/tenant")
def tenant_info() -> dict:
    return {"multi_tenant": tenancy.enabled(), "tenant": tenancy.current.get()}


class AdviseRequest(BaseModel):
    codes: list[str] | None = None
    em: str | None = None


@app.post("/encounters/{eid}/advise")
def advise_encounter(eid: str, req: AdviseRequest) -> dict:
    """Where the encounter is on the path to a claim, what the claim will hold, and what to check next.
    Pass the coder's current codes to get advice on their edits as they make them."""
    from .advisor import advise
    v = _guard(ws().view, eid)
    if v is None:
        raise HTTPException(404, "unknown encounter")
    return advise(v, req.codes, req.em)


def _ladder_levels(x_user_email: str | None) -> tuple[str | None, frozenset[int] | None]:
    """The caller's role and the levels of the review ladder it works. (None, None) with no sign-in (local
    development), where no role is checked anywhere."""
    from . import ladder
    from .users import admins_can_code
    if not BACKEND_TOKEN:
        return None, None
    u = users().get((x_user_email or "").lower()) or {}
    return u.get("role"), ladder.levels_of_role(u.get("role"), admins_can_code())


def _ladder_gate(action: str, x_user_email: str | None):
    """May this person take this action on a case, at the level it is waiting at (ladder.py)? Returns the question
    for the store to ask once it holds the case, so that the answer is about the case as it is at that moment and
    not as it was when the request arrived. The permission check before this one only says the person may review
    at all. None with no sign-in."""
    from . import ladder
    from .users import admins_can_code
    role, levels = _ladder_levels(x_user_email)
    if levels is None:
        return None

    def ask(waiting: dict) -> str | None:
        return ladder.refusal(role, admins_can_code(), waiting.get("queue"), action, waiting.get("passed"), x_user_email)
    return ask


@app.get("/encounters/{eid}/confidence-set")
def confidence_set(eid: str) -> dict:
    """The codes the live model cannot rule out for this encounter at the calibrated coverage (conformal.py)."""
    from . import conformal
    w = ws()
    view = w.view(eid)
    if not view:
        raise HTTPException(404, "unknown encounter")
    model = ((view.get("result") or {}).get("provenance") or {}).get("model_version") or w.resolve(None)
    cal = conformal.load(w.root, model)
    if cal is None:
        return {"calibrated": False, "model": model,
                "note": "no confidence set yet: an admin calibrates the model (POST /conformal/calibrate)"}
    return {"calibrated": True, **conformal.set_for(view, cal)}


@app.get("/conformal")
def conformal_status() -> dict:
    from . import conformal
    w = ws()
    return {"model": w.resolve(None), "calibration": conformal.load(w.root, w.resolve(None))}


class Calibrate(BaseModel):
    coverage: float = Field(default=0.9, ge=0.5, le=0.99)


@app.post("/conformal/calibrate")
def conformal_calibrate(body: Calibrate, x_user_email: str | None = Header(default=None)) -> dict:
    """Calibrate the live model's confidence sets: on coders' decisions when there are enough, else synthetic notes."""
    from . import conformal
    _admin_gate(x_user_email)
    return conformal.calibrate(ws(), alpha=round(1 - body.coverage, 4))


@app.get("/review-ladder")
def review_ladder(x_user_email: str | None = Header(default=None)) -> dict:
    """The levels a waiting case can be at, and which of them the caller works."""
    from . import ladder
    from . import ladder_ops
    role, levels = _ladder_levels(x_user_email)
    waiting = ladder_ops.waiting_counts(ws())
    return {"levels": [{"level": n, "name": ladder.NAMES[n], "queue": ladder.queue_of_level(n) if n > 1 else None,
                        "waiting": waiting[n]} for n in sorted(ladder.NAMES)],
            "time_limit_hours": ladder_ops.hours() or None,
            "team_lead_when": ladder_ops._rules(),
            "you": {"role": role, "levels": sorted(levels) if levels is not None else sorted(ladder.NAMES),
                    "signed_in": levels is not None}}


@app.post("/encounters/{eid}/review")
def review(eid: str, req: ReviewRequest, x_user_email: str | None = Header(default=None)) -> dict:
    # omitted em keeps the proposed E/M level; an explicit null clears it (preventive visit)
    em = req.em if "em" in req.model_fields_set else UNSET
    out = _guard(ws().review, eid, req.action, req.codes, em, req.note, req.reason, x_user_email, req.to_queue,
                 may=_ladder_gate(req.action, x_user_email))
    if req.action == "escalate":
        from . import ladder, ladder_ops
        ladder_ops.notify(ws().root, eid, ladder.level_of_queue((out.get("pending") or {}).get("queue")), req.note, x_user_email)
    out["autolearn"] = maybe_autolearn()
    return out


class QueryRequest(BaseModel):
    issues: list[str] | None = None
    provider: str | None = Field(default=None, pattern="^(ollama|openrouter|bedrock)$")


@app.post("/encounters/{eid}/query")
def provider_query(eid: str, req: QueryRequest) -> dict:
    """Draft a compliant clinician query (CDI) for an encounter the system could not code safely."""
    v = _guard(ws().view, eid)
    if v is None:
        raise HTTPException(404, "unknown encounter")
    st = v.get("state", v)
    issues = req.issues or [*(st.get("routing") or {}).get("reasons", []),
                            *((st.get("rules") or {}).get("flags", []) if isinstance(st.get("rules"), dict) else [])]
    settings = LLMSettings.from_env(req.provider)
    if not settings.ready:
        raise HTTPException(409, "No LLM configured: set OPENROUTER_API_KEY or run Ollama (see /settings/llm)")
    try:
        text = draft_query(st.get("text", ""), issues or ["documentation is ambiguous"], settings)
    except Exception as e:
        raise HTTPException(502, f"LLM call failed: {e}") from e
    return {"query": text, "issues": issues, "llm": settings.public()}


@app.get("/settings/llm")
def llm_settings() -> dict:
    """Which LLM providers are configured. Keys live in environment variables only and are never returned."""
    return {"default": LLMSettings.from_env().public(),
            "ollama": LLMSettings.from_env("ollama").public(),
            "openrouter": LLMSettings.from_env("openrouter").public(),
            "bedrock": LLMSettings.from_env("bedrock").public(),
            "privacy": "OpenRouter sends note text to a third-party API; use Ollama to keep notes on your own servers, "
                       "or Amazon Bedrock in your own AWS account under the AWS BAA."}


class EditCheck(BaseModel):
    codes: list[str] = Field(max_length=50)
    em: str | None = None
    text: str = Field(default="", max_length=50000)
    payer: str | None = Field(default=None, max_length=40)
    date_of_service: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    procedures: list[str] = Field(default_factory=list, max_length=50)
    units: dict[str, int] = Field(default_factory=dict)


@app.get("/edits/packs")
def edit_packs() -> dict:
    return edits_catalog()


@app.post("/edits/check")
def edit_check(req: EditCheck) -> dict:
    """Claim pre-check: run the edits in force for a payer and date of service on any claim, no model involved."""
    return _guard(evaluate_edits, req.codes, req.em, req.text, req.payer, req.date_of_service,
                  req.procedures, req.units)


@app.get("/encounters/{eid}/edits/replay")
def edit_replay(eid: str, payer: str | None = None, date_of_service: str | None = None) -> dict:
    return _guard(ws().replay_edits, eid, payer, date_of_service)


@app.get("/audit/access")
def access_audit(record: str | None = None, actor: str | None = None, limit: int = 500,
                 x_user_email: str | None = Header(default=None)) -> dict:
    """Who saw which patient's data in this workspace (admins). 409 if the log was altered."""
    _admin_gate(x_user_email)
    from .assurance.store import TamperedError
    try:
        return access_log.query(ws().root, record, actor, max(1, min(limit, 5000)))
    except TamperedError as e:
        from . import ops_alerts
        ops_alerts.raise_alert(ws().root, "integrity.audit", "critical", "access log altered", str(e), "integrity")
        raise HTTPException(409, f"{e}: the access log has been altered; investigate before trusting it") from e


@app.get("/ops/alerts")
def ops_alerts_list(open_only: bool = False, x_user_email: str | None = Header(default=None)) -> dict:
    """Operational alerts for this workspace (admins): open ones first, then recent."""
    _admin_gate(x_user_email)
    from . import ops_alerts
    rows = sorted(ops_alerts.state(ws().root).values(), key=lambda a: (not a["open"], -a["last"]))
    return {"alerts": [a for a in rows if a["open"] or not open_only][:200],
            "open": sum(a["open"] for a in rows), "channels": {
                "webhook": bool(os.environ.get("ALERT_WEBHOOK_URL")),
                "email": bool(os.environ.get("SMTP_HOST") and os.environ.get("ALERT_FROM") and os.environ.get("ALERT_TO"))}}


class ResolveAlert(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    note: str = Field(min_length=3, max_length=1000)


@app.post("/ops/alerts/resolve")
def ops_alerts_resolve(body: ResolveAlert, x_user_email: str | None = Header(default=None)) -> dict:
    _admin_gate(x_user_email)
    from . import ops_alerts
    try:
        return ops_alerts.resolve(ws().root, body.key, (x_user_email or "local-user").lower(), body.note)
    except KeyError as e:
        raise HTTPException(409, f"no open alert {body.key}") from e


@app.get("/encounters/{eid}/audit")
def encounter_audit(eid: str) -> list[dict]:
    """Every event for one encounter, with the model, rule and code-set versions it ran under."""
    return ws().audit(eid)


@app.get("/review-reasons")
def review_reasons() -> dict:
    from .flow import REVIEW_REASONS, TRAINABLE_REASONS
    return {"reasons": REVIEW_REASONS, "trainable": sorted(TRAINABLE_REASONS)}


@app.get("/feedback")
def feedback(limit: int = 100) -> list[dict]:
    p = ws().feedback_path
    if not p.exists():
        return []
    return [json.loads(l) for l in reversed(p.read_text().splitlines()[-limit:])]


# --------------------------------------------------------------------------- data + training
DATASETS = ARTIFACTS / "datasets"
JOBS = ARTIFACTS / "jobs"


class DatasetBody(BaseModel):
    name: str
    format: str = Field(pattern="^(csv|jsonl|json)$")
    content: str = Field(max_length=200_000_000)


class TrainBody(BaseModel):
    dataset: str = "synthetic"
    model_name: str
    epochs: int = Field(default=10, ge=1, le=100)
    n: int = Field(default=12000, ge=300, le=200000, description="synthetic only")
    target_precision: float = Field(default=0.98, ge=0.5, le=0.999)
    jepa_epochs: int = Field(default=0, ge=0, le=50, description="self-supervised JEPA pretraining epochs")
    include_feedback: bool = Field(default=False, description="add reviewed encounters to the training set")


@app.post("/datasets")
def upload_dataset(body: DatasetBody, x_user_email: str | None = Header(default=None)) -> dict:
    _admin_gate(x_user_email)
    try:
        encs, summary = to_encounters(parse_records(body.content, body.format))
    except Exception as e:
        raise HTTPException(400, f"Could not parse {body.format}: {e}") from e
    if not encs:
        raise HTTPException(400, f"No usable rows (need 'text' and 'codes'): {summary}")
    DATASETS.mkdir(parents=True, exist_ok=True)
    name = slug(body.name)
    for old in DATASETS.glob(f"{name}.*"):
        old.unlink()
    (DATASETS / f"{name}.{body.format}").write_text(body.content)
    (DATASETS / f"{name}.summary.json").write_text(json.dumps(summary))
    return {"name": name, "summary": summary, "preview": [
        {"text": e.text[:300], "codes": e.codes, "em": e.em, "specialty": e.specialty} for e in encs[:5]]}


@app.get("/datasets")
def datasets() -> list[dict]:
    out = [{"name": "synthetic", "format": "generator", "summary": {"usable": "any (generated)"}, "builtin": True}]
    for p in sorted(DATASETS.glob("*")) if DATASETS.exists() else []:
        if p.name.endswith(".summary.json"):
            continue
        s = DATASETS / f"{p.stem}.summary.json"
        out.append({"name": p.stem, "format": p.suffix.lstrip("."), "size": p.stat().st_size,
                    "summary": json.loads(s.read_text()) if s.exists() else None})
    return out


def _job_state(jid: str) -> dict:
    meta = json.loads((JOBS / f"{jid}.json").read_text())
    log = (JOBS / f"{jid}.log").read_text() if (JOBS / f"{jid}.log").exists() else ""
    pid = meta.get("pid")
    rc_file = JOBS / f"{jid}.rc"
    if rc_file.exists():
        rc = int(rc_file.read_text() or 1)
        meta["status"] = "succeeded" if rc == 0 else "failed"
    else:
        alive = pid and Path(f"/proc/{pid}").exists()
        meta["status"] = "running" if alive else "failed"
    meta["log_tail"] = log.splitlines()[-25:]
    return meta


def _running_job_for(name: str) -> str | None:
    if not JOBS.exists():
        return None
    for p in JOBS.glob("*.json"):
        try:
            meta = json.loads(p.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if meta.get("model") == name and _job_state(p.stem)["status"] == "running":
            return p.stem
    return None


@app.post("/train")
def train(body: TrainBody, x_user_email: str | None = Header(default=None)) -> dict:
    _admin_gate(x_user_email)
    name = slug(body.model_name)
    if (ws().models_dir / name).exists():
        raise HTTPException(409, f"model version '{name}' already exists; choose a new model_name - "
                                 "existing and live versions are never overwritten by training")
    running = _running_job_for(name)
    if running:
        raise HTTPException(409, f"a training job for '{name}' is already running ({running})")
    out_dir = ws().models_dir / name
    cmd = [sys.executable, "-m", "codingict.train", "--out", str(out_dir), "--epochs", str(body.epochs),
           "--target-precision", str(body.target_precision)]
    if body.dataset == "synthetic":
        cmd += ["--n", str(body.n)]
    else:
        files = [p for p in DATASETS.glob(f"{slug(body.dataset)}.*") if not p.name.endswith(".summary.json")]
        if not files:
            raise HTTPException(404, f"dataset {body.dataset} not found")
        cmd += ["--data", str(files[0])]
    if body.jepa_epochs:
        cmd += ["--jepa-epochs", str(body.jepa_epochs)]
    if body.include_feedback and ws().feedback_path.exists():
        cmd += ["--feedback", str(ws().feedback_path)]
    return _launch(cmd, name, {"kind": "train", "dataset": body.dataset, "epochs": body.epochs})


def _launch(cmd: list[str], name: str, extra: dict) -> dict:
    JOBS.mkdir(parents=True, exist_ok=True)
    jid = f"job-{uuid.uuid4().hex[:8]}"
    log = (JOBS / f"{jid}.log").open("w")
    rc = JOBS / f"{jid}.rc"
    shell = " ".join(f"'{c}'" for c in cmd) + f"; echo $? > '{rc}'"
    proc = subprocess.Popen(["/bin/sh", "-c", shell], stdout=log, stderr=subprocess.STDOUT,
                            cwd=str(Path(__file__).resolve().parents[1]))
    meta = {"id": jid, "model": name, "started": time.time(), "pid": proc.pid, **extra}
    (JOBS / f"{jid}.json").write_text(json.dumps(meta))
    return _job_state(jid)


@app.get("/jobs")
def jobs() -> list[dict]:
    if not JOBS.exists():
        return []
    items = [_job_state(p.stem) for p in JOBS.glob("*.json")]
    return sorted(items, key=lambda j: -j["started"])


@app.get("/jobs/{jid}")
def job(jid: str) -> dict:
    if not (JOBS / f"{jid}.json").exists():
        raise HTTPException(404, "unknown job")
    st = _job_state(jid)
    if st["status"] == "succeeded":
        ws().forget_model(st["model"])
    return st


# --------------------------------------------------------------------------- reinforcement learning from feedback
AUTOLEARN_STATE = ARTIFACTS / "autolearn.json"


def _feedback_count() -> int:
    p = ws().feedback_path
    return sum(1 for l in p.read_text().splitlines() if l.strip()) if p.exists() else 0


def shadow_agreement() -> dict:
    """Shadow mode: how often coders kept exactly what the router would have auto-coded."""
    p = ws().feedback_path
    recs = [json.loads(l) for l in p.read_text().splitlines() if l.strip()] if p.exists() else []
    shadow = [r for r in recs if r.get("autonomy") == "shadow" and r.get("would_auto")]
    agreed = [r for r in shadow if r.get("action") == "approve" or
              (r.get("action") == "edit" and not r.get("changed") and not r.get("em_changed"))]
    n = len(shadow)
    return {"reviewed_in_shadow": sum(r.get("autonomy") == "shadow" for r in recs), "would_auto": n,
            "agreed": len(agreed), "agreement": len(agreed) / n if n else None,
            # one-sided 95% lower bound (Wilson) so a handful of lucky agreements does not unlock autonomy
            "agreement_lower_95": _wilson_lower(len(agreed), n)}


def _wilson_lower(k: int, n: int, z: float = 1.645) -> float | None:
    if not n:
        return None
    p = k / n
    return (p + z * z / (2 * n) - z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5) / (1 + z * z / n)


def _autolearn_state() -> dict:
    st = json.loads(AUTOLEARN_STATE.read_text()) if AUTOLEARN_STATE.exists() else {"runs": [], "feedback_at_last_run": 0}
    st["every"] = AUTOLEARN_EVERY
    st["feedback"] = _feedback_count()
    st["champion"] = ws().champion()
    st["shadow"] = shadow_agreement()
    st["running"] = None
    for r in st["runs"]:
        if (JOBS / f"{r['job']}.json").exists():
            js = _job_state(r["job"])
            r["status"] = js["status"]
            if js["status"] == "running":
                st["running"] = r["job"]
    return st


def start_autolearn(reason: str) -> dict:
    st = _autolearn_state()
    if st["running"]:
        raise ValueError(f"an RL run is already in progress ({st['running']})")
    if st["feedback"] < 10:
        raise ValueError(f"need at least 10 reviewed encounters, have {st['feedback']}")
    base = st["champion"]
    k = len(st["runs"]) + 1
    name = slug(f"{base.split('-rl')[0]}-rl{k}")
    cmd = [sys.executable, "-m", "codingict.rl", "--base", str(ws().models_dir / base),
           "--feedback", str(ws().feedback_path), "--out", str(ws().models_dir / name),
           "--champion", str(ws().champion_path)]
    job = _launch(cmd, name, {"kind": "rl", "base": base, "reason": reason})
    runs = st["runs"] + [{"job": job["id"], "model": name, "base": base, "reason": reason,
                          "feedback": st["feedback"], "started": time.time()}]
    AUTOLEARN_STATE.write_text(json.dumps({"runs": runs, "feedback_at_last_run": st["feedback"]}))
    return job


def maybe_autolearn() -> dict | None:
    """Start a GRPO run on its own once CODINGICT_AUTOLEARN_EVERY new reviews have arrived."""
    if AUTOLEARN_EVERY <= 0:
        return None
    st = _autolearn_state()
    new = st["feedback"] - st.get("feedback_at_last_run", 0)
    if st["running"] or new < AUTOLEARN_EVERY:
        return {"started": False, "new_feedback": new, "every": AUTOLEARN_EVERY}
    try:
        job = start_autolearn(f"{new} new reviews")
    except ValueError as e:
        return {"started": False, "reason": str(e)}
    return {"started": True, "job": job["id"]}


@app.get("/autolearn")
def autolearn_status() -> dict:
    return _autolearn_state()


@app.post("/autolearn/run")
def autolearn_run(x_user_email: str | None = Header(default=None)) -> dict:
    _admin_gate(x_user_email)
    return _guard(start_autolearn, "manual")


# --------------------------------------------------------------------------- sign-in approval
@built_once
@lru_cache(maxsize=1)
def users() -> UserStore:
    return UserStore(ARTIFACTS / "users.sqlite")


class LoginBody(BaseModel):
    email: str = Field(max_length=320)
    name: str | None = Field(default=None, max_length=200)
    provider: str | None = Field(default=None, max_length=40)
    email_verified: bool = False
    # Microsoft only: the member's home tenant (the token's tid, sent only when the sign-in is not a guest's)
    ms_tenant: str | None = Field(default=None, max_length=64)


class DecisionBody(BaseModel):
    status: str = Field(pattern="^(pending|approved|denied)$")


class RoleBody(BaseModel):
    role: str = Field(pattern="^(coder|auditor|supervisor|physician|tenant_admin|platform_admin)$")


def _permission_gate(x_user_email: str | None, permission: str) -> str | None:
    if not BACKEND_TOKEN:
        return None
    email = (x_user_email or "").lower()
    if not email:
        raise HTTPException(403, "signed-in user required")
    u = users().get(email)
    if not u or u["status"] != "approved":
        raise HTTPException(403, "signed-in, approved user required")
    if permission not in permissions_for(u["role"]):
        raise HTTPException(403, f"role {u['role']} cannot {permission}")
    return email


# A physician holds review:write only to answer what is passed up to level 3 of a ladder: the coding review, and the
# India desk's approve, deny, settle, pass-up and send-back. Payments, reconciliation, assignment, appeals and
# write-offs stay with the desk and billing teams, so the same permission does not open them for a physician.
_PHYSICIAN_WRITES = re.compile(r"^/encounters/[^/]+/review$|^/tpa/claims/[^/]+/(approve|deny|settle|pass-up|send-back)$")


def _physician_gate(x_user_email: str | None, permission: str, path: str) -> None:
    if permission != "review:write" or not BACKEND_TOKEN:
        return
    u = users().get((x_user_email or "").lower()) or {}
    if u.get("role") == "physician" and not _PHYSICIAN_WRITES.match(path):
        raise HTTPException(403, "a physician answers cases passed up to them; this step is for the desk or billing team")


def _require_admin(x_user_email: str | None, permission: str = "users:approve") -> str:
    email = (x_user_email or "").lower()
    if not email:
        raise HTTPException(403, "admin only")
    u = users().get(email)
    if not u or u["status"] != "approved" or permission not in permissions_for(u["role"]):
        raise HTTPException(403, "admin only")
    return email


def _admin_gate(x_user_email: str | None) -> None:
    """System-wide actions (training, dataset uploads, deleting flows) are for admins only.
    With no BACKEND_TOKEN (local development) there is no sign-in, so the gate is open."""
    if BACKEND_TOKEN:
        _permission_gate(x_user_email, "admin:tenant")


@app.post("/auth/users/login")
def user_login(body: LoginBody) -> dict:
    """Record a sign-in; new people wait as `pending` until an admin approves them."""
    return _guard(users().login, body.email, body.name, body.provider, body.email_verified, body.ms_tenant)


@app.get("/auth/users/{email}")
def user_status(email: str) -> dict:
    u = users().get(email)
    if u is None:
        raise HTTPException(404, "unknown user")
    return u


@app.get("/auth/pending-count")
def user_pending_count(x_user_email: str | None = Header(default=None)) -> dict:
    _require_admin(x_user_email)
    return {"pending": users().pending_count()}


@app.get("/auth/users")
def user_list(x_user_email: str | None = Header(default=None)) -> list[dict]:
    _require_admin(x_user_email)
    return users().all()


@app.post("/auth/users/{email}")
def user_decide(email: str, body: DecisionBody, x_user_email: str | None = Header(default=None)) -> dict:
    admin = _require_admin(x_user_email)
    return _guard(users().decide, email, body.status, admin)


@app.post("/auth/users/{email}/role")
def user_role(email: str, body: RoleBody, x_user_email: str | None = Header(default=None)) -> dict:
    actor = _require_admin(x_user_email, "roles:write")
    return _guard(users().set_role, email, body.role, actor)
