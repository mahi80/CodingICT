"""Visual flows: a node palette plus a compiler from flow JSON to a LangGraph graph.

A flow is what the drag-and-drop editor saves:

    {"id": "default", "name": "...", "settings": {"model": "synthetic-v1"},
     "nodes": [{"id": "n1", "type": "model.transformer", "config": {...}, "position": {...}}],
     "edges": [{"source": "n1", "sourceHandle": "out", "target": "n2"}]}

`compile_flow` validates the flow and builds a `StateGraph` in which every node
is one palette entry. A node with several output ports (a router or a gate)
becomes a conditional edge, and `review.human` pauses with `interrupt()`.
"""

from __future__ import annotations

import hashlib
import json
import operator
import time
import urllib.request
from dataclasses import dataclass, field
from typing import Annotated, Any, Callable, TypedDict

import numpy as np
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from . import ladder
from .codes import EM_LEVELS, title
from .edits import PAYERS, evaluate as evaluate_edits
from .pipeline import CodingPipeline, specialty_of
from .rules import RULE_IDS, RulesResult, apply_guidelines, extract_facts
from .synth import SPECIALTIES


def _merge(a: dict, b: dict) -> dict:
    return {**(a or {}), **(b or {})}


class FlowState(TypedDict, total=False):
    encounter_id: str
    flow_id: str
    text: str
    payer: str
    date_of_service: str
    charge: float | None
    probs: list[float]
    transformer_probs: list[float]
    baseline_probs: list[float]
    llm: dict
    evidence: dict
    concepts: list[str]
    rules: dict
    facts: dict
    em: str | None
    mdm: dict
    features: dict
    routing: dict
    result: dict
    review: dict
    claim: dict
    customer_config: dict   # the snapshot of customer configuration records this encounter is decided under
    hold: dict              # set when a claim that would finalize without a coder is held (see _hold_gate)
    intake_hold: str        # why a received document goes to a coder whatever the coding says (interop_api)
    status: str
    ports: Annotated[dict, _merge]
    outputs: Annotated[dict, _merge]
    trace: Annotated[list[dict], operator.add]


# --------------------------------------------------------------------------- palette

@dataclass
class Field_:
    name: str
    label: str
    type: str  # number | select | multiselect | text | boolean
    default: Any = None
    options: list[str] | None = None
    help: str = ""


@dataclass
class NodeType:
    type: str
    label: str
    category: str  # input | model | logic | review | output
    description: str
    outputs: list[str]
    fields: list[Field_] = field(default_factory=list)
    requires: list[str] = field(default_factory=list)  # state keys that must be produced upstream
    produces: list[str] = field(default_factory=list)
    run: Callable | None = None

    def to_json(self) -> dict:
        return {"type": self.type, "label": self.label, "category": self.category,
                "description": self.description, "outputs": self.outputs,
                "inputs": 0 if self.category == "input" else 1,
                "requires": self.requires, "produces": self.produces,
                "fields": [f.__dict__ for f in self.fields]}


PALETTE: dict[str, NodeType] = {}


def node(type_: str, label: str, category: str, description: str, outputs: list[str] | None = None,
         fields: list[Field_] | None = None, requires: list[str] | None = None, produces: list[str] | None = None):
    def deco(fn):
        PALETTE[type_] = NodeType(type_, label, category, description, outputs if outputs is not None else ["out"],
                                  fields or [], requires or [], produces or [], fn)
        return fn
    return deco


# Context passed to every node at run time.
@dataclass
class Ctx:
    pipe: CodingPipeline
    feedback_path: Any = None
    flow_version: float | None = None
    auto_llm: bool = False  # every autonomous path runs an LLM second opinion before the claim


def _rules_obj(s: dict) -> RulesResult:
    r = s["rules"]
    return RulesResult(codes=r["codes"], audit=r["audit"], flags=r["flags"])


def _present(s: dict, ctx: Ctx, routing: dict | None = None) -> dict:
    pipe = ctx.pipe
    pt = np.array(s.get("probs") or [0.0] * len(pipe.labels))
    if "em" not in s:
        em, mdm = None, pipe.level_em(s["text"])[1]
    else:
        em, mdm = s["em"], s["mdm"]
    routing = routing or s.get("routing") or {"decision": "auto", "router_score": None, "router_threshold": None,
                                              "reasons": [], "watch": []}
    feats = s.get("features") or {}
    out = pipe.present(s["text"], pt, s.get("evidence") or {}, s.get("concepts") or [], _rules_obj(s),
                       s.get("facts") or {}, em, mdm, feats, routing)
    out["provenance"].update(flow_id=s.get("flow_id"), flow_version=ctx.flow_version)
    return out


@node("input.note", "Clinical note", "input",
      "Entry point. Receives the encounter note text (from the API, an EHR feed or a batch file).",
      produces=["text"])
def _input(s, cfg, ctx):
    return {"status": "coding"}


@node("model.transformer", "Transformer extractor", "model",
      "Label-wise-attention transformer (optionally JEPA-pretrained) reads the note and outputs clinical concepts with per-code evidence spans.",
      fields=[Field_("threshold", "Decision threshold", "number", None, help="Blank = 0.5, or the AutoML threshold if the model is transformer-only")],
      requires=["text"], produces=["concepts", "probs", "transformer_probs", "evidence"])
def _transformer(s, cfg, ctx):
    pipe = ctx.pipe
    pt, evidence = pipe.transformer.explain(s["text"])
    thr = cfg.get("threshold") or (pipe.threshold if pipe.blend == 1.0 else 0.5)
    return {"probs": pt.tolist(), "transformer_probs": pt.tolist(), "evidence": evidence,
            "concepts": pipe.concepts_from(pt, thr)}


@node("model.tfidf", "TF-IDF baseline", "model",
      "Classic TF-IDF + logistic regression. A second opinion for discrepancy checks, or the primary extractor.",
      fields=[Field_("threshold", "Decision threshold", "number", 0.5),
              Field_("primary", "Use as primary extractor", "boolean", False,
                     help="Set when no transformer is in the flow")],
      requires=["text"], produces=["baseline_probs"])
def _tfidf(s, cfg, ctx):
    pipe = ctx.pipe
    pb = pipe.baseline.predict_proba([s["text"]])[0]
    out = {"baseline_probs": pb.tolist()}
    if cfg.get("primary"):
        out["probs"] = pb.tolist()
        out["concepts"] = pipe.concepts_from(pb, cfg.get("threshold") or 0.5)
    return out


@node("model.ensemble", "AutoML ensemble", "model",
      "Blends transformer and TF-IDF probabilities. Blend weight and threshold are chosen automatically on dev claim accuracy at training time.",
      fields=[Field_("blend", "Transformer weight (0-1)", "number", None, help="Blank = AutoML-selected"),
              Field_("threshold", "Decision threshold", "number", None, help="Blank = AutoML-selected")],
      requires=["transformer_probs", "baseline_probs"], produces=["concepts", "probs"])
def _ensemble(s, cfg, ctx):
    pipe = ctx.pipe
    w = pipe.blend if cfg.get("blend") is None else float(cfg["blend"])
    p = w * np.array(s["transformer_probs"]) + (1 - w) * np.array(s["baseline_probs"])
    return {"probs": p.tolist(), "concepts": pipe.concepts_from(p, cfg.get("threshold"))}


@node("rules.icd10", "ICD-10-CM guideline rules", "logic",
      "Turns concepts into claim codes: combination codes, Excludes1, integral symptoms, BMI, laterality queries. Full audit trail.",
      fields=[Field_("enabled", "Enabled rules", "multiselect", list(RULE_IDS), options=list(RULE_IDS))],
      requires=["concepts"], produces=["codes"])
def _rules(s, cfg, ctx):
    facts = extract_facts(s["text"])
    enabled = set(cfg["enabled"]) if cfg.get("enabled") is not None else None
    r = apply_guidelines(s["concepts"], **facts, enabled=enabled)
    return {"rules": {"codes": r.codes, "audit": r.audit, "flags": r.flags}, "facts": facts}


@node("em.mdm", "E/M leveling (MDM)", "logic",
      "Assigns the office visit level from medical decision making: problems, data and risk (2 of 3).",
      requires=["text"], produces=["em"])
def _em(s, cfg, ctx):
    em, mdm = ctx.pipe.level_em(s["text"])
    return {"em": em, "mdm": mdm}


def _arr(s: dict, key: str):
    return np.array(s[key]) if s.get(key) is not None else None


INTAKE_QUEUE = "documents"


def _holds(s: dict, ctx) -> list[dict]:
    """Why this claim may not be finalized without a coder, whatever the flow looks like: nothing was coded, an
    Intelligence Assurance pause, or a customer convention from the configuration snapshot the encounter started with."""
    from . import customer_config
    from .assurance.controls import forced_review
    root = ctx.feedback_path.parent if getattr(ctx, "feedback_path", None) is not None else None
    codes = list(s["rules"]["codes"])
    out = []
    if not codes:
        # A claim with no diagnosis cannot be billed, and "nothing found" is not a coding decision a model may make
        # alone: the visit would leave the work queue uncoded.
        out.append({"source": "no_codes", "record": None, "queue": None,
                    "reason": "No diagnosis code was found in this note; a coder must code it or close it"})
    paused = forced_review(root, codes)
    if paused:
        out.append({"source": "assurance", "record": None, "queue": None, "reason": paused})
    if s.get("intake_hold"):
        # A received document this system does not code on its own (an inpatient or emergency visit, a note with
        # almost no text): it waits for a coder in the documents queue, with the codes proposed as a starting point.
        out.append({"source": "document", "record": None, "queue": INTAKE_QUEUE, "reason": s["intake_hold"]})
    return out + customer_config.holds(root, s.get("customer_config"), codes, s.get("text") or "")


def _held_routing(routing: dict, held: list[dict]) -> dict:
    out = {**routing, "decision": "review", "holds": held,
           "reasons": list(routing.get("reasons") or []) + [h["reason"] for h in held]}
    paused = next((h["reason"] for h in held if h["source"] == "assurance"), None)
    if paused:
        out["assurance_hold"] = paused
    return out


def _hold_gate(s, cfg, ctx):
    """Runs in front of every 'Finalize claim' step. A claim a coder has already decided passes. Anything else is
    checked against the holds, so no flow shape can finalize a held claim on its own."""
    if s.get("review"):
        return {"_port": "clear"}
    held = _holds(s, ctx)
    if not held:
        return {"_port": "clear"}
    base = s.get("routing") or {"router_score": None, "router_threshold": None, "watch": []}
    routing = _held_routing(base, held)
    queue = next((h["queue"] for h in held if h.get("queue")), None) or "holds"
    return {"routing": routing, "hold": {"queue": queue, "holds": held}, "result": _present(s, ctx, routing),
            "_port": "held"}


def _hold_review(s, cfg, ctx):
    return _review(s, {"queue": (s.get("hold") or {}).get("queue") or "holds"}, ctx)


@node("route.automl", "AutoML router", "logic",
      "Predicts P(claim fully correct) with the model family AutoML selected (logistic, forests, boosting, LightGBM or MLP). "
      "High scores go straight to billing only when every proposed code family clears its QA-calibrated bar, the charge is "
      "within the auto-coding cap and an LLM second opinion agrees.",
      outputs=["auto", "review"],
      fields=[Field_("threshold", "Auto-code threshold", "number", None, help="Blank = threshold calibrated to the target precision"),
              Field_("charge_cap", "Auto-coding charge cap", "number", None,
                     help="Blank = cap saved with the router; claims above it go to a human"),
              Field_("autonomy", "Autonomy", "select", "auto", options=["auto", "shadow"],
                     help="shadow = a coder confirms every claim; the router's would-be decision is recorded, so "
                          "automation is earned on measured agreement before it is switched on")],
      requires=["concepts", "codes", "em"], produces=["routing"])
def _router(s, cfg, ctx):
    pipe = ctx.pipe
    p = np.array(s["probs"])
    pt, pb = _arr(s, "transformer_probs"), _arr(s, "baseline_probs")
    rules = _rules_obj(s)
    feats = pipe.features(s["text"], p, s["concepts"], rules, s["em"], s["mdm"], pt, pb)
    thr = float(cfg["threshold"]) if cfg.get("threshold") is not None else None
    cap = float(cfg["charge_cap"]) if cfg.get("charge_cap") is not None else None
    shadow = (cfg.get("autonomy") or "auto") == "shadow"
    auto_llm = bool(getattr(ctx, "auto_llm", False))
    # Outside shadow mode an auto-code needs the LLM verdict: either a downstream LLM step will run
    # (auto_llm) or an upstream LLM step already agreed; otherwise the router fails closed here.
    routing = pipe.route(p, rules, feats, pt, pb, threshold=thr, text=s["text"], charge=s.get("charge"),
                         charge_cap=cap, llm=s.get("llm"), require_llm=not shadow and not auto_llm)
    routing["would_auto"] = routing["decision"] == "auto"
    if routing["decision"] == "auto":
        # Intelligence Assurance can pause auto-coding for a code family or the whole workspace (assurance/controls.py),
        # and a customer convention can say a coder must see this claim (customer_config). The router only reads those
        # decisions; people make and lift them. Checking here saves the steps after the router; the hold gate in front
        # of every 'Finalize claim' step is what guarantees it for every flow shape.
        held = _holds(s, ctx)
        if held:
            routing = _held_routing(routing, held)
    if shadow:
        routing["autonomy"] = "shadow"
        if routing["decision"] == "auto":
            routing = {**routing, "decision": "review", "reasons": list(routing.get("reasons") or []) + [
                f"Shadow mode: the router would have auto-coded this claim (score {routing['router_score'] or 0:.2f}); "
                "a coder confirms it while automation is being earned"]}
    s2 = {**s, "features": feats}
    return {"features": feats, "routing": routing, "result": _present(s2, ctx, routing),
            "_port": routing["decision"]}


@node("gate.consensus", "Discrepancy check", "logic",
      "Sends the claim to a human whenever any check disagrees: transformer vs TF-IDF, a guideline flag, or an LLM objection (if an LLM step ran).",
      outputs=["agree", "discrepancy"], requires=["concepts", "codes"])
def _consensus(s, cfg, ctx):
    issues = list(s["rules"]["flags"])
    diff = ctx.pipe.disagreement(_arr(s, "transformer_probs"), _arr(s, "baseline_probs"))
    if diff:
        issues.append("Transformer and TF-IDF disagree on: " + ", ".join(diff))
    llm = s.get("llm") or {}
    if llm and (not llm.get("agree", False) or llm.get("error")):
        issues.append(f"LLM ({llm.get('model')}) objects: {llm.get('rationale', '')}")
    out = {"_port": "discrepancy" if issues else "agree"}
    if issues:
        out["result"] = _present(s, ctx, {"decision": "review", "router_score": None, "router_threshold": None,
                                          "reasons": issues, "watch": []})
    return out


@node("llm.review", "LLM second opinion", "model",
      "A large language model (OpenRouter, Amazon Bedrock or local Ollama) audits the proposed codes and E/M against the note. Agreement is "
      "required before a claim can be finalized without a human; any objection, low confidence or outage goes to a person.",
      outputs=["agree", "disagree"],
      fields=[Field_("provider", "Provider", "select", "default", options=["default", "ollama", "openrouter", "bedrock"],
                     help="default = CODINGICT_LLM_PROVIDER on the server"),
              Field_("model", "Model", "text", "", help="Blank = server default (OLLAMA_MODEL / OPENROUTER_MODEL / BEDROCK_MODEL_ID)"),
              Field_("min_confidence", "Minimum LLM confidence to accept", "number", 0.7),
              Field_("on_error", "If the LLM is unavailable", "select", "disagree", options=["disagree"],
                     help="An unavailable LLM always sends the claim to a human")],
      requires=["codes", "em"], produces=["llm"])
def _llm_review(s, cfg, ctx):
    from .llm import LLMError, LLMSettings, review_codes

    prov = None if cfg.get("provider") in (None, "", "default") else cfg["provider"]
    settings = LLMSettings.from_env(prov, cfg.get("model") or None)
    try:
        v = dict(review_codes(s["text"], s["rules"]["codes"], s.get("em"), settings))
        ok = bool(v.get("agree")) and float(v.get("confidence") or 0) >= float(cfg.get("min_confidence") or 0) \
            and not v.get("error")
        if v.get("agree") and not ok:
            v["agree"] = False
            v["rationale"] = f"(confidence {float(v.get('confidence') or 0):.2f} below {cfg.get('min_confidence')}) " + \
                str(v.get("rationale") or "")
    except (LLMError, ValueError) as e:
        v = {"agree": False, "error": str(e)[:300], "provider": settings.provider,
             "model": settings.model, "confidence": 0.0, "rationale": f"LLM unavailable: {str(e)[:200]}"}
        ok = False
    if not ok and not v.get("error"):
        ok, v = _verify_llm(s, v, ok)
    result = dict(s.get("result") or _present(s, ctx))
    note = f"LLM ({v.get('provider')}/{v.get('model')}): {v.get('rationale', '')}"
    if ok:
        result["watch"] = list(result.get("watch") or []) + [note]
    else:
        extra = []
        if v.get("missing_codes"):
            extra.append("LLM suggests adding: " + ", ".join(v["missing_codes"]))
        if v.get("unsupported_codes"):
            extra.append("LLM says unsupported: " + ", ".join(v["unsupported_codes"]))
        if v.get("em_agree") is False:
            extra.append(f"LLM suggests E/M {v.get('suggested_em')}")
        for o in (v.get("verification") or {}).get("objections", []):
            if o["outcome"] != "unresolved":
                extra.append(f"Independent check ({o['rule']}): LLM objection to {o['code']} {o['outcome']}: {o['reason']}")
        result.update(decision="review", reasons=list(result.get("reasons") or []) + [note] + extra)
    if ok and (v.get("verification") or {}).get("all_rejected"):
        result["watch"] = list(result.get("watch") or []) + [
            f"LLM objection to {o['code']} set aside by rule {o['rule']}: {o['reason']}" for o in v["verification"]["objections"]]
    result["llm"] = v
    if result.get("provenance"):
        result["provenance"] = {**result["provenance"], "llm": {"provider": v.get("provider"), "model": v.get("model")}}
    return {"llm": v, "result": result, "_port": "agree" if ok else "disagree"}


def _verify_llm(s, v, ok):
    """Check the LLM's objections with explicit rules (intelligence/verifier.py). The result is always recorded.
    Only when CODINGICT_LLM_OBJECTIONS=verified, and every objection was rejected by a rule, does the LLM count as
    agreeing; by default any objection still sends the claim to a person, as before."""
    import os
    from .intelligence.verifier import verify
    from .llm import injection_signals
    if injection_signals(s["text"]):
        return ok, v
    try:
        check = verify(s["text"], list(s["rules"]["codes"]), v, s.get("date_of_service"))
    except Exception as e:  # a verifier fault never lets a claim through
        return ok, {**v, "verification": {"error": f"{type(e).__name__}"}}
    v = {**v, "verification": check}
    if os.environ.get("CODINGICT_LLM_OBJECTIONS", "all").lower() == "verified" and check["all_rejected"]:
        return True, {**v, "agree_after_verification": True}
    return ok, v


@node("gate.validation", "Validation gate", "logic",
      "Straight-through processing only when every check passes. Hard findings (guideline conflicts, invalid "
      "codes, out-of-distribution notes) always fail; soft findings (negated, historical, family or uncertain "
      "supporting text, codes outside the loaded release, unusual vocabulary) fail when 'block on' includes them.",
      outputs=["pass", "exception"],
      fields=[Field_("block_on", "Block on", "select", "hard+soft", options=["hard", "hard+soft"])],
      requires=["codes", "em"])
def _gate_validation(s, cfg, ctx):
    result = dict(s.get("result") or _present(s, ctx))
    blocking = {"hard"} | ({"soft"} if (cfg.get("block_on") or "hard+soft") == "hard+soft" else set())
    hits = [f for f in result.get("validation", []) if f["severity"] in blocking]
    if hits:
        result.update(decision="review", reasons=list(result.get("reasons") or []) +
                      [f"Validation ({f['severity']}): {f['message']}" for f in hits])
    return {"result": result, "_port": "exception" if hits else "pass"}


@node("edits.prebill", "Pre-bill claim edits", "logic",
      "Versioned, deterministic claim edits for the payer on the date of service (structure, Excludes1, "
      "secondary-only codes, specificity, age, E/M support, payer policy). 'deny' edits mean the claim would be "
      "rejected as built; 'review' edits mean likely denial or audit risk. Nothing is learned: same claim, same "
      "date, same answer.",
      outputs=["pass", "exception"],
      fields=[Field_("payer", "Payer", "select", "from encounter", options=["from encounter", *PAYERS]),
              Field_("block_on", "Block on", "select", "deny+review", options=["deny", "deny+review"])],
      requires=["codes", "em"])
def _edits(s, cfg, ctx):
    payer = cfg.get("payer") or "from encounter"
    payer = (s.get("payer") or "none") if payer == "from encounter" else payer
    result = dict(s.get("result") or _present(s, ctx))
    rules = s.get("rules") or {}
    ed = evaluate_edits(rules["codes"], s.get("em"), s["text"], payer, s.get("date_of_service"),
                        s.get("procedures") or rules.get("procedures"), s.get("units") or rules.get("units"))
    blocking = {"deny"} | ({"review"} if (cfg.get("block_on") or "deny+review") == "deny+review" else set())
    hits = [f for f in ed["findings"] if f["severity"] in blocking]
    result["edits"] = ed
    if result.get("provenance"):
        result["provenance"] = {**result["provenance"], "edit_packs": {p["id"]: p["version"] for p in ed["packs"]}}
    if hits:
        result.update(decision="review", reasons=list(result.get("reasons") or []) +
                      [f"Claim edit {f['edit']} ({f['severity']}): {f['message']}" for f in hits])
    return {"result": result, "payer": payer, "_port": "exception" if hits else "pass"}


@node("gate.flags", "Rule-flag gate", "logic",
      "Sends encounters with any guideline flag (Excludes1 conflict, missing laterality ...) down the 'flagged' path.",
      outputs=["clean", "flagged"], requires=["codes"])
def _gate_flags(s, cfg, ctx):
    return {"_port": "flagged" if s["rules"]["flags"] else "clean"}


@node("gate.confidence", "Confidence gate", "logic",
      "Passes only when every concept probability is far from the decision boundary.",
      outputs=["pass", "fail"],
      fields=[Field_("min_margin", "Minimum margin from threshold", "number", 0.35)],
      requires=["concepts"])
def _gate_conf(s, cfg, ctx):
    pt = np.array(s["probs"])
    margin = float(np.min(np.abs(pt - ctx.pipe.threshold))) if len(pt) else 0.0
    return {"_port": "pass" if margin >= float(cfg.get("min_margin", 0.35)) else "fail"}


@node("gate.specialty", "Specialty filter", "logic",
      "Routes by the encounter's specialty, e.g. send behavioral health to a dedicated coder pool.",
      outputs=["match", "other"],
      fields=[Field_("specialties", "Specialties", "multiselect", [], options=list(SPECIALTIES))],
      requires=["text"])
def _gate_spec(s, cfg, ctx):
    return {"_port": "match" if specialty_of(s["text"]) in set(cfg.get("specialties") or []) else "other"}


@node("review.human", "Human coder review", "review",
      "Pauses the flow (LangGraph interrupt) until a coder approves or edits the codes in the review queue.",
      fields=[Field_("queue", "Queue name", "text", "general")],
      requires=["codes"])
def _review(s, cfg, ctx):
    queue = cfg.get("queue") or "general"
    result = s.get("result")
    if not result or result.get("decision") != "review":
        reasons = [f"Routed to the '{queue}' queue by this flow"] + list(s["rules"]["flags"])
        result = _present(s, ctx, {"decision": "review", "router_score": None, "router_threshold": None,
                                   "reasons": reasons, "watch": []})
    # A customer convention that matches this claim names the queue it is reviewed in, whatever sent it to review,
    # and the coder is told the convention applies. It is worked out from the encounter's own snapshot, so it is the
    # same every time this step runs again.
    matched = [h for h in _holds(s, ctx) if h["source"] in ("customer_convention", "document")]
    # Several conventions can name a queue. The case goes to the one of the highest level (ladder.py): a convention
    # that asks for a team lead is not undone by another that names a coder's queue.
    start = ladder.highest([h.get("queue") for h in matched]) or queue
    # Rules the organisation set start some cases with a team lead (ladder_ops.py); each one says why.
    from . import ladder_ops
    lead = ladder_ops.start_reasons(s, result)
    if lead and ladder.level_of_queue(start) < 2:
        start = ladder.TEAM_LEAD_QUEUE
        result = {**result, "reasons": list(result.get("reasons") or []) + [r for r in lead if r not in (result.get("reasons") or [])]}
    # The level-1 queue the case comes back to when it is sent down: where it starts, or this step's own queue when
    # a convention starts it at a higher level.
    home = start if ladder.level_of_queue(start) == 1 else ladder.home_of(queue)
    queue = start
    unsaid = [h["reason"] for h in matched if h["reason"] not in (result.get("reasons") or [])]
    if unsaid:
        result = {**result, "reasons": list(result.get("reasons") or []) + unsaid}
    passed: list[dict] = []                      # every move so far: who passed the case where, and why
    while True:
        decision = interrupt({"encounter_id": s["encounter_id"], "queue": queue, "level": ladder.level_of_queue(queue),
                              "home_queue": home, "passed": passed, "reasons": result["reasons"],
                              "proposed_codes": s["rules"]["codes"], "proposed_em": s.get("em")})
        action = decision.get("action")
        if action == "escalate":                 # stays paused, one level up or in another team's queue
            to = decision.get("to_queue") or ladder.queue_above(queue) or queue
        elif action == "return":                 # stays paused, one level down
            to = ladder.queue_below(queue, home) or queue
        else:
            break
        passed = passed + [{"action": action, "from": queue, "to": to, "by": decision.get("reviewer"),
                            "note": decision.get("note"), "at": decision.get("at")}]
        if ladder.level_of_queue(to) == 1:
            home = to
        queue = to
    return {"review": {**decision, "queue": queue, "passed": passed}, "result": result,
            "status": "query_sent" if decision.get("action") == "reject" else "reviewed"}


# Reasons a coder can give. Only corrections that say the system was wrong become training signal
# (blueprint: edits may reflect preference, payer policy or missing context, not model error).
REVIEW_REASONS = {
    "model_error": "System missed or added a code",
    "guideline": "Coding guideline applied incorrectly",
    "specificity": "More specific code documented",
    "documentation_gap": "Documentation incomplete or ambiguous",
    "payer_policy": "Payer-specific requirement",
    "preference": "Local or coder preference",
    "other": "Other",
}
TRAINABLE_REASONS = {"model_error", "guideline", "specificity"}


def _trainable(review: dict) -> bool:
    if review.get("action") == "approve":
        return True  # a coder confirmed the proposal is right
    return review.get("action") == "edit" and review.get("reason") in TRAINABLE_REASONS


@node("output.claim", "Finalize claim", "output",
      "Ends the flow: writes the final claim (codes + E/M) and logs coder corrections for retraining.",
      outputs=[], requires=["codes"])
def _claim(s, cfg, ctx):
    review = s.get("review") or {}
    if review.get("action") == "reject":  # documentation must be clarified first: no claim leaves
        return {"claim": None, "status": "query_sent", **({} if s.get("result") else {"result": _present(s, ctx)})}
    proposed_codes, proposed_em = s["rules"]["codes"], s.get("em")
    if review.get("action") == "edit":
        codes, em = review.get("codes", proposed_codes), review.get("em", proposed_em)
    else:
        codes, em = proposed_codes, proposed_em
    claim = {
        "encounter_id": s["encounter_id"],
        "icd10": [{"code": c, "title": title(c)} for c in codes],
        "em": {"code": em, "title": EM_LEVELS.get(em, "")} if em else None,
        "source": "coder" if review else "autonomous",
        "reviewer_note": review.get("note"),
        "changed_from_proposal": sorted(set(codes) ^ set(proposed_codes)) or None,
        "em_changed": em != proposed_em,
        "finalized_at": time.time(),
    }
    # The coder has the final say, but the claim records whether it would pass the edits in force.
    claim["edits"] = evaluate_edits(codes, em, s["text"], s.get("payer") or "none", s.get("date_of_service"))
    if review and ctx.feedback_path is not None:
        ctx.feedback_path.parent.mkdir(parents=True, exist_ok=True)
        with ctx.feedback_path.open("a") as f:
            f.write(json.dumps({
                "encounter_id": s["encounter_id"], "flow_id": s.get("flow_id"), "text": s["text"],
                "specialty": specialty_of(s["text"]), "queue": review.get("queue"),
                "router_score": (s.get("routing") or {}).get("router_score"),
                "proposed_codes": proposed_codes, "proposed_em": proposed_em,
                "final_codes": codes, "final_em": em, "action": review.get("action"),
                "note": review.get("note"), "reason": review.get("reason"), "reviewer": review.get("reviewer"),
                "trainable": _trainable(review), "ts": time.time(),
                "would_auto": (s.get("routing") or {}).get("would_auto"),
                "autonomy": (s.get("routing") or {}).get("autonomy", "auto"),
                "charge": s.get("charge"),
                "changed": claim["changed_from_proposal"], "em_changed": claim["em_changed"],
            }) + "\n")
    out = {"claim": claim, "status": "finalized"}
    if not s.get("result"):
        out["result"] = _present(s, ctx)
    return out


@node("output.webhook", "Send to billing (webhook)", "output",
      "POSTs the claim JSON to a billing / practice-management endpoint, then continues.",
      fields=[Field_("url", "Webhook URL", "text", ""), Field_("dry_run", "Dry run (don't send)", "boolean", True)],
      requires=["codes"])
def _webhook(s, cfg, ctx):
    if (s.get("review") or {}).get("action") == "reject":
        return {"outputs": {"webhook": {"sent": False, "state": "not_prepared", "reason": "provider query pending"}}}
    payload = {"encounter_id": s["encounter_id"], "codes": s["rules"]["codes"], "em": s.get("em")}
    if (s.get("review") or {}).get("action") == "edit":
        payload.update(codes=s["review"].get("codes", payload["codes"]), em=s["review"].get("em", payload["em"]))
    # Same encounter + same claim content = same key, so a retry after a timeout cannot create a duplicate
    # claim downstream (the receiver must honour Idempotency-Key).
    key = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:32]
    payload["provenance"] = (s.get("result") or {}).get("provenance")
    prev = (s.get("outputs") or {}).get("webhook") or {}
    if prev.get("state") == "acknowledged" and prev.get("idempotency_key") == key:
        return {}
    if cfg.get("dry_run", True) or not cfg.get("url"):
        return {"outputs": {"webhook": {"sent": False, "state": "prepared", "idempotency_key": key, "payload": payload}}}
    try:
        req = urllib.request.Request(cfg["url"], data=json.dumps(payload).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Idempotency-Key": key})
        with urllib.request.urlopen(req, timeout=5) as r:
            return {"outputs": {"webhook": {"sent": True, "state": "acknowledged", "status": r.status, "idempotency_key": key}}}
    except Exception as e:  # recorded, never fatal for coding; retrying reuses the same key
        return {"outputs": {"webhook": {"sent": False, "state": "unknown", "idempotency_key": key, "error": str(e)[:200]}}}


# --------------------------------------------------------------------------- validation + compile

class FlowError(ValueError):
    def __init__(self, errors: list[dict]):
        super().__init__("; ".join(e["message"] for e in errors))
        self.errors = errors


def validate_flow(flow: dict) -> list[dict]:
    """Return a list of {node?, message, level} problems. Empty list = runnable."""
    errs: list[dict] = []
    nodes = {n["id"]: n for n in flow.get("nodes", [])}
    edges = flow.get("edges", [])

    def err(msg, nid=None, level="error"):
        errs.append({"node": nid, "message": msg, "level": level})

    for nid, n in nodes.items():
        if n.get("type") not in PALETTE:
            err(f"Unknown node type '{n.get('type')}'", nid)
    if errs:
        return errs
    inputs = [nid for nid, n in nodes.items() if n["type"] == "input.note"]
    if len(inputs) != 1:
        err("A flow needs exactly one 'Clinical note' input node")
        return errs
    if not any(n["type"] == "output.claim" for n in nodes.values()):
        err("A flow needs at least one 'Finalize claim' output node")

    out: dict[str, dict[str, str]] = {nid: {} for nid in nodes}
    for e in edges:
        s, t = e.get("source"), e.get("target")
        if s not in nodes or t not in nodes:
            err(f"Edge {s}->{t} points at a missing node")
            continue
        port = e.get("sourceHandle") or "out"
        ports = PALETTE[nodes[s]["type"]].outputs
        if port not in ports:
            port = ports[0] if len(ports) == 1 else port
        if port not in ports:
            err(f"'{PALETTE[nodes[s]['type']].label}' has no output '{port}'", s)
            continue
        if port in out[s]:
            err(f"Output '{port}' of '{PALETTE[nodes[s]['type']].label}' is connected twice; use one edge per output", s)
        out[s][port] = t
        if nodes[t]["type"] == "input.note":
            err("Nothing can connect into the input node", t)

    # Reachability and cycles from the input.
    seen, stack, order = set(), [(inputs[0], [])], []
    while stack:
        nid, path = stack.pop()
        if nid in path:
            err("Flows must not contain loops", nid)
            continue
        if nid in seen:
            continue
        seen.add(nid)
        order.append(nid)
        for t in out[nid].values():
            stack.append((t, path + [nid]))
    for nid in nodes:
        if nid not in seen:
            err(f"'{PALETTE[nodes[nid]['type']].label}' is not reachable from the input", nid, "warning")
    for nid in seen:
        nt = PALETTE[nodes[nid]["type"]]
        for p in nt.outputs:
            if p not in out[nid]:
                err(f"Output '{p}' of '{nt.label}' is not connected", nid)

    # Every path from the input must produce what each node requires.
    def walk(nid: str, have: set[str], path: list[str]):
        if nid in path:
            return
        nt = PALETTE[nodes[nid]["type"]]
        cfg = nodes[nid].get("config") or {}
        missing = [r for r in nt.requires if r not in have]
        if missing:
            err(f"'{nt.label}' needs {', '.join(missing)} from an earlier step on every path "
                f"(add {', '.join(_producer_hint(m) for m in missing)})", nid)
            return
        produced = set(nt.produces)
        if nt.type == "model.tfidf" and cfg.get("primary"):
            produced |= {"concepts", "probs"}
        for t in out[nid].values():
            walk(t, have | produced, path + [nid])

    walk(inputs[0], set(), [])
    # de-duplicate messages from multiple paths
    uniq, seen_msgs = [], set()
    for e in errs:
        k = (e["node"], e["message"])
        if k not in seen_msgs:
            seen_msgs.add(k)
            uniq.append(e)
    return uniq


def _producer_hint(key: str) -> str:
    for nt in PALETTE.values():
        if key in nt.produces:
            return f"'{nt.label}'"
    return key


def _auto_paths_safe(flow: dict) -> bool:
    """True when every path from a router's auto port to a finalized claim passes an LLM step
    (or a human review). Flows saved before this guard existed fail closed at the router."""
    nodes = {n["id"]: n for n in flow.get("nodes", [])}
    out: dict[str, list[str]] = {nid: [] for nid in nodes}
    for e in flow.get("edges", []):
        if e.get("source") in nodes and e.get("target") in nodes:
            out[e["source"]].append(e["target"])
    routers = [nid for nid, n in nodes.items() if n["type"] == "route.automl"]
    if not routers:
        return False

    def safe_from(nid: str, seen: frozenset[str], guarded: bool) -> bool:
        if nid in seen:
            return True
        nt = nodes[nid]["type"]
        guarded = guarded or nt in ("llm.review", "review.human")
        if nt == "output.claim":
            return guarded
        if not out[nid]:
            return True
        return all(safe_from(t, seen | {nid}, guarded) for t in out[nid])

    for r in routers:
        auto_targets = [e["target"] for e in flow.get("edges", [])
                        if e.get("source") == r and (e.get("sourceHandle") or "out") == "auto"
                        and e.get("target") in nodes]
        if not auto_targets or not all(safe_from(t, frozenset(), False) for t in auto_targets):
            return False
    return True


def compile_flow(flow: dict, ctx: Ctx, checkpointer=None):
    problems = [e for e in validate_flow(flow) if e["level"] == "error"]
    if problems:
        raise FlowError(problems)
    if ctx is not None:
        ctx.auto_llm = _auto_paths_safe(flow)
    nodes = {n["id"]: n for n in flow["nodes"]}
    out: dict[str, dict[str, str]] = {nid: {} for nid in nodes}
    for e in flow["edges"]:
        ports = PALETTE[nodes[e["source"]]["type"]].outputs
        port = e.get("sourceHandle") or "out"
        if port not in ports and len(ports) == 1:
            port = ports[0]
        out[e["source"]][port] = e["target"]

    g = StateGraph(FlowState)
    for nid, n in nodes.items():
        nt = PALETTE[n["type"]]
        cfg = {f.name: f.default for f in nt.fields} | (n.get("config") or {})

        def make(nt=nt, cfg=cfg, nid=nid):
            def run(state: FlowState) -> dict:
                t = time.perf_counter()
                upd = nt.run(state, cfg, ctx) or {}
                port = upd.pop("_port", None)
                if port is not None:
                    upd["ports"] = {nid: port}
                upd["trace"] = [{"node": nid, "type": nt.type, "label": nt.label, "port": port,
                                 "ms": round((time.perf_counter() - t) * 1000, 2)}]
                return upd
            return run

        g.add_node(nid, make())

    # Every 'Finalize claim' step gets a hold gate in front of it, and a review step the gate sends held claims to.
    # They are not in the palette: a flow cannot be drawn without them.
    claims = [nid for nid, n in nodes.items() if n["type"] == "output.claim"]
    for cid in claims:
        def gate(state: FlowState, cid=cid) -> dict:
            upd = _hold_gate(state, {}, ctx)
            port = upd.pop("_port")
            upd["ports"] = {hold_gate_id(cid): port}
            if port == "held":  # a clear gate leaves no mark on the trace
                upd["trace"] = [{"node": hold_gate_id(cid), "type": "gate.hold", "label": "Hold check", "port": port,
                                 "ms": 0.0}]
            return upd

        def held_review(state: FlowState, cid=cid) -> dict:
            upd = _hold_review(state, {}, ctx)
            upd["trace"] = [{"node": hold_review_id(cid), "type": "review.hold", "label": "Held for a coder",
                             "port": None, "ms": 0.0}]
            return upd

        g.add_node(hold_gate_id(cid), gate)
        g.add_node(hold_review_id(cid), held_review)
        g.add_conditional_edges(hold_gate_id(cid), lambda s, cid=cid: s["ports"][hold_gate_id(cid)],
                                {"clear": cid, "held": hold_review_id(cid)})
        g.add_edge(hold_review_id(cid), cid)

    def target(nid: str) -> str:
        return hold_gate_id(nid) if nid in claims else nid

    entry = next(nid for nid, n in nodes.items() if n["type"] == "input.note")
    g.add_edge(START, entry)
    for nid, n in nodes.items():
        nt = PALETTE[n["type"]]
        if not nt.outputs:
            g.add_edge(nid, END)
        elif len(nt.outputs) == 1:
            g.add_edge(nid, target(out[nid][nt.outputs[0]]))
        else:
            g.add_conditional_edges(nid, lambda s, nid=nid: s["ports"][nid],
                                    {port: target(t) for port, t in out[nid].items()})
    return g.compile(checkpointer=checkpointer)


HOLD_GATE, HOLD_REVIEW = "__hold", "__hold_review"


def hold_gate_id(claim_node: str) -> str:
    return claim_node + HOLD_GATE


def hold_review_id(claim_node: str) -> str:
    return claim_node + HOLD_REVIEW


def flow_node(node_id: str) -> str:
    """The flow step a graph node belongs to: the hold gate and its review step belong to their 'Finalize claim'."""
    for suffix in (HOLD_REVIEW, HOLD_GATE):
        if node_id.endswith(suffix):
            return node_id[: -len(suffix)]
    return node_id


def palette() -> list[dict]:
    return [nt.to_json() for nt in PALETTE.values()]


# --------------------------------------------------------------------------- built-in flows

def _n(id_, type_, x, y, config=None):
    return {"id": id_, "type": type_, "position": {"x": x, "y": y}, "config": config or {}}


def _e(s, t, h="out"):
    return {"id": f"{s}-{h}-{t}", "source": s, "sourceHandle": h, "target": t}


def default_flows(model: str) -> list[dict]:
    standard = {
        "id": "autonomous-coding", "name": "Autonomous coding with review", "settings": {"model": model},
        "description": "Transformer + TF-IDF -> AutoML ensemble -> guideline rules -> E/M -> calibrated AutoML router -> "
                       "LLM second opinion -> claim. Anything the router, code-family bars, charge cap or LLM disputes goes to a coder.",
        "nodes": [
            _n("note", "input.note", 0, 130), _n("tf", "model.transformer", 210, 40),
            _n("tfidf", "model.tfidf", 210, 220), _n("ens", "model.ensemble", 420, 130),
            _n("rules", "rules.icd10", 630, 130), _n("em", "em.mdm", 840, 130),
            _n("router", "route.automl", 1050, 130), _n("llm", "llm.review", 1260, 40),
            _n("review", "review.human", 1260, 280), _n("claim", "output.claim", 1470, 130),
        ],
        "edges": [_e("note", "tf"), _e("tf", "tfidf"), _e("tfidf", "ens"), _e("ens", "rules"), _e("rules", "em"), _e("em", "router"),
                  _e("router", "llm", "auto"), _e("router", "review", "review"),
                  _e("llm", "claim", "agree"), _e("llm", "review", "disagree"), _e("review", "claim")],
    }
    bh = {
        "id": "behavioral-health-review", "name": "Behavioral health always reviewed", "settings": {"model": model},
        "description": "Example policy flow: behavioral health encounters always go to a specialist queue; flagged claims go to general review.",
        "nodes": [
            _n("note", "input.note", 0, 200), _n("tf", "model.transformer", 210, 200),
            _n("rules", "rules.icd10", 420, 200), _n("em", "em.mdm", 630, 200),
            _n("spec", "gate.specialty", 840, 200, {"specialties": ["Behavioral health"]}),
            _n("flags", "gate.flags", 1050, 320), _n("bhq", "review.human", 1050, 60, {"queue": "behavioral-health"}),
            _n("gq", "review.human", 1260, 420, {"queue": "general"}), _n("claim", "output.claim", 1470, 200),
        ],
        "edges": [_e("note", "tf"), _e("tf", "rules"), _e("rules", "em"), _e("em", "spec"),
                  _e("spec", "bhq", "match"), _e("spec", "flags", "other"), _e("bhq", "claim"),
                  _e("flags", "claim", "clean"), _e("flags", "gq", "flagged"), _e("gq", "claim")],
    }
    cognitive = {
        "id": "cognitive-coding", "name": "Cognitive coding (LLM second opinion)", "settings": {"model": model},
        "description": "Zero-touch only when every gate passes: AutoML router, validation (assertion context, code set, "
                       "out-of-distribution, injected instructions), pre-bill claim edits, an LLM audit (Ollama or "
                       "OpenRouter) and model consensus. Any exception goes to a human.",
        "nodes": [
            _n("note", "input.note", 0, 130), _n("tf", "model.transformer", 210, 40),
            _n("tfidf", "model.tfidf", 210, 220), _n("ens", "model.ensemble", 420, 130),
            _n("rules", "rules.icd10", 630, 130), _n("em", "em.mdm", 840, 130),
            _n("router", "route.automl", 1050, 130), _n("valid", "gate.validation", 1260, 40),
            _n("edits", "edits.prebill", 1470, 40),
            _n("llm", "llm.review", 1680, 40), _n("check", "gate.consensus", 1890, 40),
            _n("review", "review.human", 1890, 300), _n("claim", "output.claim", 2120, 130),
        ],
        "edges": [_e("note", "tf"), _e("tf", "tfidf"), _e("tfidf", "ens"), _e("ens", "rules"), _e("rules", "em"),
                  _e("em", "router"), _e("router", "valid", "auto"), _e("router", "review", "review"),
                  _e("valid", "edits", "pass"), _e("valid", "review", "exception"),
                  _e("edits", "llm", "pass"), _e("edits", "review", "exception"),
                  _e("llm", "check", "agree"), _e("llm", "review", "disagree"),
                  _e("check", "claim", "agree"), _e("check", "review", "discrepancy"), _e("review", "claim")],
    }
    pilot = {
        "id": "pilot-shadow", "name": "Pilot: shadow mode + pre-bill edits", "settings": {"model": model},
        "description": "How a new customer starts: autonomy is off, so a coder confirms every claim while the router's "
                       "would-be decisions are recorded. Pre-bill edits for the payer run before review, and the "
                       "Learning page reports how often the router and the coders agreed, so automation is switched "
                       "on only for cohorts where it has been earned.",
        "nodes": [
            _n("note", "input.note", 0, 130), _n("tf", "model.transformer", 210, 40),
            _n("tfidf", "model.tfidf", 210, 220), _n("ens", "model.ensemble", 420, 130),
            _n("rules", "rules.icd10", 630, 130), _n("em", "em.mdm", 840, 130),
            _n("router", "route.automl", 1050, 130, {"autonomy": "shadow"}),
            _n("edits", "edits.prebill", 1260, 130), _n("review", "review.human", 1470, 130),
            _n("claim", "output.claim", 1680, 130),
        ],
        "edges": [_e("note", "tf"), _e("tf", "tfidf"), _e("tfidf", "ens"), _e("ens", "rules"), _e("rules", "em"),
                  _e("em", "router"), _e("router", "claim", "auto"), _e("router", "edits", "review"),
                  _e("edits", "review", "pass"), _e("edits", "review", "exception"), _e("review", "claim")],
    }
    return [standard, bh, cognitive, pilot]


from . import flow_steps  # noqa: E402,F401  (registers the extra steps)
