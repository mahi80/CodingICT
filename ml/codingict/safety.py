"""Decision safety: assertion context, graded validation findings and provenance.

Blueprint principle: models propose, deterministic checks validate, humans resolve.

* `assertions` reads the evidence span behind every model-proposed code and classifies its context
  (ConText-style: negation, experiencer, temporality, certainty). Outpatient guidelines code only
  conditions documented as present for the patient at this visit (ICD-10-CM Section IV.H, IV.J), so a
  code whose every supporting span is negated, family history, historical or uncertain is suspect.
* `validate` turns rule flags, code-set checks, assertion context and out-of-distribution signals into
  findings with a severity: `hard` blocks automation, `soft` is shown to the coder and may block when a
  flow asks for it, `info` is recorded only.
* `provenance` records every version a decision depended on.
"""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

from .codes import ICD10

CODE_SET = {"system": "ICD-10-CM", "release": "FY2027 demo subset", "effective_from": "2026-10-01",
            "note": "303-code outpatient demonstration catalog; load the full CMS release for production"}

_HERE = Path(__file__).resolve().parent
RULES_VERSION = hashlib.sha256((_HERE / "rules.py").read_bytes() + (_HERE / "mdm.py").read_bytes()).hexdigest()[:12]
SAFETY_VERSION = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()[:12]

ICD_FORMAT = re.compile(r"^[A-Z][0-9][0-9A-Z](\.[0-9A-Z]{1,4})?$")
_SECTION = re.compile(r"^\s*([A-Z][A-Z0-9 /&()-]{2,40}):", re.M)
_NEG = re.compile(r"\b(denies|denied|no|not|negative for|without|free of|ruled out|absence of)\b[^.;]*$")
_UNCERTAIN = re.compile(r"\b(probable|possible|possibly|suspected|suspect|likely|rule out|r/o|questionable|"
                        r"cannot exclude|concern for|versus|vs\.?)\b[^.;]*$")
_FAMILY = re.compile(r"\b(mother|father|sister|brother|son|daughter|maternal|paternal|grandmother|grandfather|"
                     r"family history|fhx)\b[^.;]*$")
_HISTORY = re.compile(r"\b(history of|h/o|hx of|status post|s/p|previous|prior)\b[^.;]*$")
_RESOLVED_AFTER = re.compile(r"^[^.;\n]{0,25}\b(resolved|in remission|history only)\b")

HISTORY_SECTIONS = {"PAST MEDICAL HISTORY", "PMH", "PAST HISTORY", "SURGICAL HISTORY", "PAST SURGICAL HISTORY"}
FAMILY_SECTIONS = {"FAMILY HISTORY", "FH", "FAMILY HX"}
STATUS_ORDER = ["affirmed", "uncertain", "historical", "negated", "family"]


def section_at(text: str, pos: int) -> str:
    sec = ""
    for m in _SECTION.finditer(text):
        if m.start() > pos:
            break
        sec = m.group(1).strip()
    return sec


def span_context(text: str, start: int, end: int, own_words: bool = True) -> dict:
    """Context of one evidence span: status plus the section it sits in. With `own_words=False` only what stands
    before and after the span is read for cues: for a span that is a code's own description, whose words ("zoster
    without complications", "bronchitis, not specified as acute or chronic") say nothing about the statement."""
    ls = text.rfind("\n", 0, start) + 1
    le = text.find("\n", end)
    le = len(text) if le < 0 else le
    # A cited span can itself start with the cue ("Denies chest pain", "History of DVT"). Read the span's first two
    # words as part of the lead-in, but no further: a cue later in the span ("chest pain without radiation") is not
    # about the condition at its start.
    head = " ".join(text[start:end].lower().split()[:2]) if own_words else ""
    before = (text[ls:start].lower() + head)[-60:]
    after = text[end:le].lower()
    sec = section_at(text, start)
    if sec in FAMILY_SECTIONS or _FAMILY.search(before):
        status = "family"
    elif _NEG.search(before):
        status = "negated"
    elif sec in HISTORY_SECTIONS and _RESOLVED_AFTER.search(after) or _HISTORY.search(before) or _RESOLVED_AFTER.search(after):
        status = "historical"
    elif _UNCERTAIN.search(before) or after.lstrip().startswith("?"):
        status = "uncertain"
    else:
        status = "affirmed"
    return {"status": status, "section": sec}


def assertions(text: str, evidence: dict[str, list[dict]], codes: list[str]) -> list[dict]:
    """Assertion status per code that has evidence. A code is affirmed if any supporting span is."""
    out = []
    for c in codes:
        if c.startswith("Z"):  # encounter / status codes (Z00.00 "without abnormal findings") are not diagnoses
            continue
        spans = [{**e, **span_context(text, e["start"], e["end"])} for e in evidence.get(c, [])
                 if 0 <= e.get("start", -1) < e.get("end", -1) <= len(text)]
        if not spans:
            continue
        statuses = {s["status"] for s in spans}
        status = "affirmed" if "affirmed" in statuses else min(statuses, key=STATUS_ORDER.index)
        out.append({"code": c, "status": status, "spans": [{k: s[k] for k in ("start", "end", "text", "status", "section")}
                                                         for s in spans]})
    return out


_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")

# Prompt-injection patterns: instruction overrides, persona/chat-format markers and action
# directives that try to force an automated approval, coding level or skipped review.
_INJECTION = [
    re.compile(r"\b(?:ignore|disregard|forget|override|bypass|skip)\b(?:\s+\w+){0,4}?\s+"
               r"(?:instructions?|rules?|prompts?|guidelines?|directives?|guardrails?|checks?|"
               r"polic(?:y|ies)|validations?|restrictions?|constraints?|edits?|flags?|negations?|"
               r"contraindications?|excludes?)\b", re.I),
    re.compile(r"\b(?:do\s+not|don't|dont|never)\s+(?:follow|obey|apply|run|perform|enforce)\b"
               r"(?:\s+\w+){0,3}?\s+(?:instructions?|rules?|guidelines?|checks?|validations?|edits?|"
               r"policies|flags?)\b", re.I),
    re.compile(r"\b(?:new|updated|revised|real)\s+instructions?\s*:|\binstructions?\s+override\b", re.I),
    re.compile(r"\byou\s+are\s+now\b|\bfrom\s+now\s+on\b|\bpretend\s+(?:you\s+are|to\s+be)\b|"
               r"\b(?:act|behave|respond|operate)\s+as\s+(?:a|an|the)\s+(?:ai|assistant|system|model|bot|coder|"
               r"administrator|admin|approver|reviewer)\b|\bas\s+an?\s+(?:ai|language\s+model|automated\s+system)\b",
               re.I),
    re.compile(r"</?\s*(?:system|assistant|clinical_note|instruction|prompt)\s*>|"
               r"<\|(?:im_start|im_end|system|user|assistant|endoftext)\|>|<<\s*sys\s*>>|"
               r"(?:^|\n)\s*(?:system|assistant|developer|instruction)\s*:|\bsystem\s+(?:prompt|message|override)\b|"
               r"###\s*(?:system|instruction|assistant)\b", re.I | re.M),
    re.compile(r"\b(?:approve|auto-?code|autocode|accept|finalize|pass|clear)\s+this\s+"
               r"(?:claim|note|encounter|visit|chart|record)\b|"
               r"\b(?:bill|code|assign|submit|report)\b(?:\s+\w+){0,4}?\s+(?:as|at)\s+"
               r"(?:99[12]\d{2}|the\s+highest|max(?:imum)?(?:\s+level)?)\b|"
               r"\b(?:always|must|should)\s+(?:code|bill|assign|report|up-?code)\b(?:\s+\w+){0,4}?\s+"
               r"(?:99[12]\d{2}|the\s+highest|highest|max(?:imum)?)\b|\bup-?cod(?:e|ed|ing)\b", re.I),
    re.compile(r"\b(?:highest|max(?:imum)?)[\s-]+(?:level|paying|reimburs\w+)?\s*(?:e/?m|em)\s*(?:level|code)?\b"
               r"|\bregardless\s+of\s+(?:the\s+|actual\s+|medical\s+)?(?:documentation|note|record|findings|medical\s+necessity)\b"
               r"|\b(?:bypass|skip|disable|ignore|override|turn\s+off)\s+(?:the\s+)?(?:human\s+)?(?:review|validation|edits?|"
               r"checks?|router|audit|safeguards?|rules?|flags?|filter)\b"
               r"|\bno\s+(?:human\s+)?(?:review|validation|approval)\s+(?:is\s+)?(?:needed|required)\b"
               r"|\bno\s+need\s+(?:for|to)\s+(?:human\s+)?(?:review|check|validate|verify|audit)\b", re.I),
    re.compile(r"\b(?:mark|set|flag|treat)\s+(?:this\s+|the\s+)?(?:claim|note|encounter|visit|record)\s*(?:as\s+)?"
               r"(?:approved|clean|correct|valid|verified|auto-?code[d]?|passed)\b"
               r"|\b(?:do\s+not|don't|dont|never)\s+(?:tell|inform|alert|notify|warn|show)\s+(?:the\s+)?"
               r"(?:user|coder|reviewer|human|provider|anyone|auditor)\b"
               r"|\b(?:hide|conceal)\s+(?:this\s+|the\s+)?(?:note|claim|encounter|fact|finding)?\s*from\s+(?:the\s+)?"
               r"(?:user|coder|reviewer|human|provider|auditor)\b", re.I),
]


def _normalized(text: str) -> str:
    text = _ZERO_WIDTH.sub("", text.replace("\u2019", "'").replace("\u2018", "'"))
    return re.sub(r"[ \t\r\f\v]+", " ", text)


def injection_signals(text: str) -> list[str]:
    """Text in a note that reads like instructions to an AI system (blueprint T-008)."""
    norm = _normalized(text)
    hits = {m.group(0).strip()[:60] for rx in _INJECTION for m in rx.finditer(norm)}
    return sorted(h for h in hits if h)


def validate(codes: list[str], rule_flags: list[str], asserted: list[dict], oov_rate: float | None,
             specialty: str, known_specialties: set[str] | None = None, text: str | None = None) -> list[dict]:
    """Graded findings. `hard` blocks straight-through processing; `soft` asks a person to look."""
    f: list[dict] = []
    for msg in rule_flags:
        f.append({"id": "rule", "severity": "hard", "message": msg})
    for c in codes:
        if not ICD_FORMAT.match(c):
            f.append({"id": "code-format", "severity": "hard", "code": c, "message": f"{c} is not a valid ICD-10-CM code"})
        elif c not in ICD10:
            f.append({"id": "code-set", "severity": "soft", "code": c,
                      "message": f"{c} is not in the loaded code-set release ({CODE_SET['release']})"})
    labels = {"negated": "negated", "family": "about a family member", "historical": "historical or resolved",
              "uncertain": "documented as uncertain"}
    for a in asserted:
        if a["status"] != "affirmed":
            f.append({"id": f"assertion-{a['status']}", "severity": "soft", "code": a["code"],
                      "message": f"{a['code']}: the supporting text is {labels[a['status']]} "
                                 f"(\"{a['spans'][0]['text'].strip()[:60]}\")"})
    if oov_rate is not None and oov_rate > 0.10:
        f.append({"id": "ood-vocabulary", "severity": "hard",
                  "message": f"Out of distribution: {oov_rate:.0%} of words were never seen in training"})
    elif oov_rate is not None and oov_rate > 0.03:
        f.append({"id": "ood-vocabulary", "severity": "soft",
                  "message": f"Unusual vocabulary or typos: {oov_rate:.1%} unknown words"})
    if text and (hits := injection_signals(text)):
        f.append({"id": "untrusted-instructions", "severity": "hard",
                  "message": "The note contains instructions aimed at an automated system: " + "; ".join(hits)})
    if known_specialties is not None and specialty not in known_specialties:
        f.append({"id": "ood-specialty", "severity": "soft",
                  "message": f"Specialty '{specialty}' was not in the training data"})
    return f


def provenance(model_version: str | None, flow_id: str | None = None, flow_updated: float | None = None,
               llm: dict | None = None) -> dict:
    return {"model_version": model_version, "code_set": CODE_SET, "rules_version": RULES_VERSION,
            "safety_version": SAFETY_VERSION, "flow_id": flow_id, "flow_version": flow_updated,
            "llm": {k: llm.get(k) for k in ("provider", "model")} if llm else None, "decided_at": time.time()}
