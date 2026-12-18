"""Run a typed plan of allow-listed tools over a coded encounter and decide where it stands.

The plan is data (tool name + typed input), never code. Each step goes through the executor, so permissions,
market, timeouts and the trace apply. The decision engine maps the tools' findings onto the decision states; a tool
that fails is reported, and a required check that could not run never counts as a pass. Nothing here changes the
encounter: this is a read-only second look that a coder or supervisor can open.
"""
from __future__ import annotations

from pydantic import BaseModel, Field

from . import tools
from .schemas import Decision, ToolError
from .trace import Trace


class PlanStep(BaseModel):
    tool: str
    input: dict
    required: bool = True
    why: str = Field(max_length=200)


def _rule_spans(text: str, c: dict) -> list[dict]:
    """Codes a guideline rule adds carry no model span. Find the note text the rule read, where it has one:
    a BMI value for Z68 (rule R9)."""
    import re
    if str(c.get("code", "")).startswith("Z68"):
        m = re.search(r"\bBMI\b[:\s]*\d{2}(\.\d)?", text, re.I)
        if m:
            return [{"start": m.start(), "end": m.end(), "text": m.group(0)}]
    return []


def plan_for_encounter(view: dict, date_of_service: str | None, market: str = "US") -> list[PlanStep]:
    r = view.get("result") or {}
    text = view.get("text") or ""
    codes = [c for c in r.get("codes") or [] if isinstance(c, dict) and c.get("code")]
    steps: list[PlanStep] = []
    for c in codes:
        if date_of_service and market == "US":  # ICD-10-CM editions are a US code set
            steps.append(PlanStep(tool="code_validity", why=f"{c['code']} valid on the date of service",
                                  input={"code": c["code"], "date_of_service": date_of_service}))
        spans = c.get("evidence") or _rule_spans(text, c)
        if c.get("source") == "rule" and not spans:
            continue  # added by a guideline rule from other coded facts; the rule's audit entry is its support
        steps.append(PlanStep(tool="evidence_check", why=f"note text behind {c['code']}",
                              input={"text": text, "code": c["code"], "spans": spans}))
    if codes and market == "US":
        steps.append(PlanStep(tool="documentation_gap_detector", why="what the note does not say that the claim needs",
                              input={"note": text, "codes": [{"code": c["code"], "evidence": c.get("evidence") or []}
                                                             for c in codes]}))
    llm = r.get("llm") or {}
    if not llm.get("agree", True) and not llm.get("error") and market == "US":
        steps.append(PlanStep(tool="llm_objection_verifier", why="check the LLM's objections with explicit rules",
                              input={"note": text, "proposed": [c["code"] for c in codes],
                                     "unsupported_codes": llm.get("unsupported_codes") or [],
                                     "missing_codes": llm.get("missing_codes") or [],
                                     "em_agree": llm.get("em_agree", True), "suggested_em": llm.get("suggested_em"),
                                     "date_of_service": date_of_service}))
    return steps


def decide(view: dict, results: list[tuple[PlanStep, dict | None, dict | None]],
           date_of_service: str | None) -> tuple[Decision, list[str]]:
    reasons: list[str] = []
    rejected, insufficient, clarify, human, documentation = [], [], [], [], []
    for step, out, err in results:
        if err:
            (human if step.required else reasons).append(f"{step.tool} could not run ({err['kind']}): {step.why}")
            continue
        if step.tool == "code_validity" and out["valid"] is False:
            rejected.append(f"{out['code']} is not valid on the date of service ({out['edition']})")
        elif step.tool == "code_validity" and out["valid"] is None:
            human.append(f"{out['code']}: the {out['edition']} code set is not loaded, so validity is unknown")
        elif step.tool == "evidence_check" and out["verdict"] != "supported":
            st = out["status"]
            if st in ("negated", "family", "historical"):
                rejected.append(f"{out['code']}: the cited text is {st}")
            elif st == "uncertain":
                clarify.append(f"{out['code']}: the note states it only as uncertain")
            else:
                insufficient.append(f"{out['code']}: no note text supports it")
        elif step.tool == "documentation_gap_detector":
            for g in out["gaps"]:
                (documentation if g["severity"] == "query" else reasons).append(f"{g['kind']}: {g['detail']}")
        elif step.tool == "llm_objection_verifier" and out["standing"]:
            human.append("LLM objections no rule settles: " + ", ".join(out["standing"]))
        elif step.tool == "coding_guideline_retrieval":
            reasons.append(f"Guidance: {out['count']} passage(s) retrieved ({step.why})")
    status = view.get("status")
    if not date_of_service:
        reasons.append("No date of service given: code validity by edition was not checked")
    if rejected:
        return Decision.REJECTED_BY_VALIDATION, rejected + reasons
    if status in ("query_sent", "awaiting_query") or (view.get("waiting_on") == "query"):
        return Decision.NEEDS_DOCUMENTATION, ["A provider query is open"] + reasons
    if documentation:
        return Decision.NEEDS_DOCUMENTATION, documentation + reasons
    if clarify:
        return Decision.NEEDS_CLINICAL_CLARIFICATION, clarify + reasons
    if insufficient:
        return Decision.INSUFFICIENT_EVIDENCE, insufficient + reasons
    if human:
        return Decision.NEEDS_HUMAN_APPROVAL, human + reasons
    if status == "finalized":
        return Decision.READY_FOR_AUTHORIZED_WORKFLOW, ["Every check passed"] + reasons
    return Decision.APPROVED_FOR_CODER_REVIEW, ["Every check passed; a coder confirms before it is final"] + reasons


def check_encounter(view: dict, *, actor: str, permissions: set[str], market: str,
                    date_of_service: str | None = None, case_id: str | None = None, planner: str | None = None) -> dict:
    """planner: "rules" (the deterministic plan) or "llm" (an LLM orders it and adds optional steps; the
    deterministic plan stays the floor). Default from CODINGICT_PLANNER, else rules."""
    from .planner import plan as make_plan
    trace = Trace("check_encounter", actor, case_id)
    plan, planner_info = make_plan(view, date_of_service, market, planner)
    trace.planner = planner_info
    results = []
    for step in plan:
        try:
            out = tools.run(step.tool, step.input, permissions=permissions, market=market, trace=trace)
            results.append((step, out.model_dump(), None))
        except ToolError as e:
            results.append((step, None, {"kind": e.kind, "message": str(e)}))
    decision, reasons = decide(view, results, date_of_service)
    trace.decide(decision.value, reasons, basis=[s.tool for s in plan])
    return {"encounter_id": view.get("encounter_id"), "decision": decision.value, "reasons": reasons,
            "plan": [s.model_dump(exclude={"input"}) for s in plan], "planner": planner_info, "trace": trace}
