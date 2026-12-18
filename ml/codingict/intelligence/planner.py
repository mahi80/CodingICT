"""The intelligence planner (plan §4.3): an LLM proposes a typed plan, code turns it into tool calls.

What the LLM may do:
- choose tools from an allow-list and, for each, which of the encounter's own codes it applies to;
- order the steps and add optional ones (guideline retrieval for a code it wants grounded).

What it may not do, enforced here rather than asked for in the prompt:
- write tool inputs: every input is built by code from the encounter, so the LLM never writes a payload;
- drop a required check: the deterministic plan is a floor, and any required step the LLM left out is put back;
- invent tools or codes: anything outside the allow-list or the encounter is dropped and recorded.

It never sees the note. It gets the codes, the market, the status and a summary of the second opinion. Any failure
(no LLM configured, an error, an answer that does not fit the schema) falls back to the deterministic plan, and
the result says which planner ran and why.

Off unless ``CODINGICT_PLANNER=llm``. Each plan is one LLM call.
"""
from __future__ import annotations

import json
import os
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from .orchestrator import PlanStep, plan_for_encounter

PLANNABLE = ("code_validity", "evidence_check", "documentation_gap_detector", "llm_objection_verifier",
             "coding_guideline_retrieval")


class ProposedStep(BaseModel):
    tool: Literal["code_validity", "evidence_check", "documentation_gap_detector", "llm_objection_verifier",
                  "coding_guideline_retrieval"]
    codes: list[str] = Field(default_factory=list, max_length=50)
    why: str = Field(default="", max_length=200)


class ProposedPlan(BaseModel):
    intent: str = Field(default="", max_length=120)
    steps: list[ProposedStep] = Field(max_length=40)


SYSTEM = """You plan the checks a medical-coding verification system runs on one coded outpatient encounter.
You do not see the note. You choose tools from this list and, for each, which of the encounter's codes it is for:
- code_validity: is the code valid in the code-set edition for the date of service (US only)
- evidence_check: does the note text cited for the code support it
- documentation_gap_detector: what the note does not say that the claim needs (whole encounter; codes ignored)
- llm_objection_verifier: test the second opinion's objections against explicit rules (whole encounter)
- coding_guideline_retrieval: fetch official guideline passages for a code whose coding is easy to get wrong
Put the checks most likely to stop the claim first. Use only codes listed in the input.
Answer ONLY with JSON: {"intent": "<few words>", "steps": [{"tool": "...", "codes": ["..."], "why": "<= 15 words"}]}"""


def _brief(view: dict, date_of_service: str | None, market: str) -> dict:
    r = view.get("result") or {}
    llm = r.get("llm") or {}
    return {"market": market, "status": view.get("status"), "date_of_service_known": bool(date_of_service),
            "codes": [{"code": c["code"], "title": c.get("title") or "", "source": c.get("source") or "model",
                       "cited_text": bool(c.get("evidence"))}
                      for c in r.get("codes") or [] if isinstance(c, dict) and c.get("code")],
            "second_opinion": {"ran": bool(llm) and not llm.get("error"), "agrees": llm.get("agree", True),
                               "objections": len(llm.get("unsupported_codes") or []) + len(llm.get("missing_codes") or [])}}


def _key(s: PlanStep) -> tuple[str, str]:
    return s.tool, str(s.input.get("code") or "")


def merge(floor: list[PlanStep], proposed: ProposedPlan, view: dict, date_of_service: str | None,
          market: str) -> tuple[list[PlanStep], list[str]]:
    """Order the floor's steps as the LLM asked, add its optional extras, put back what it left out."""
    known = {c["code"]: c for c in (view.get("result") or {}).get("codes") or [] if isinstance(c, dict) and c.get("code")}
    by_key: dict[tuple[str, str], PlanStep] = {}
    for s in floor:
        by_key.setdefault(_key(s), s)
    whole = {"documentation_gap_detector", "llm_objection_verifier"}
    out: list[PlanStep] = []
    used: set[tuple[str, str]] = set()
    notes: list[str] = []
    for p in proposed.steps:
        if p.tool in whole:
            k = (p.tool, "")
            if k in by_key and k not in used:
                out.append(by_key[k]); used.add(k)
            elif k not in by_key:
                notes.append(f"{p.tool}: not applicable to this encounter, skipped")
            continue
        for code in p.codes:
            if code not in known:
                notes.append(f"{p.tool}: {code} is not on this encounter, dropped")
                continue
            k = (p.tool, code)
            if k in used:
                continue
            if k in by_key:
                out.append(by_key[k]); used.add(k)
            elif p.tool == "coding_guideline_retrieval":
                title = known[code].get("title") or ""
                inp = {"query": f"ICD-10-CM coding guideline {code} {title}".strip()[:4000], "k": 3}
                if date_of_service:
                    inp["service_date"] = date_of_service
                out.append(PlanStep(tool=p.tool, input=inp, required=False,
                                    why=(p.why or f"guidance for {code}")[:200]))
                used.add(k)
            else:
                notes.append(f"{p.tool} for {code}: not applicable (e.g. no date of service, or no cited text), skipped")
    for s in floor:
        if _key(s) not in used:
            out.append(s)
            used.add(_key(s))
            if s.required:
                notes.append(f"{s.tool} {s.input.get('code') or ''}".strip() + ": required, added back")
    return out, notes


def plan(view: dict, date_of_service: str | None, market: str, mode: str | None = None) -> tuple[list[PlanStep], dict]:
    floor = plan_for_encounter(view, date_of_service, market)
    mode = (mode or os.environ.get("CODINGICT_PLANNER", "rules")).lower()
    info: dict = {"mode": "rules", "requested": mode}
    if mode != "llm":
        return floor, info
    from ..llm import LLMError, LLMSettings, _parse_json, chat
    settings = LLMSettings.from_env()
    if not settings.ready:
        return floor, {**info, "fallback": "no LLM is configured"}
    try:
        raw = chat([{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": json.dumps(_brief(view, date_of_service, market))}], settings)
        proposed = ProposedPlan.model_validate(_parse_json(raw))
    except (LLMError, ValidationError, ValueError) as e:
        return floor, {**info, "fallback": f"{type(e).__name__}: {str(e)[:160]}"}
    steps, notes = merge(floor, proposed, view, date_of_service, market)
    return steps, {"mode": "llm", "requested": mode, "model": settings.model, "intent": proposed.intent, "notes": notes}
