"""Evidence correctness per coded span and the unified extraction finding schema.

Two call shapes are supported:
  * score_spans(note_text, [{"code": ..., "evidence": [...]}, ...]) -> summary dict with per-code verdicts and rates.
  * score_spans(encounter_or_result, codes) -> list of per-code verdicts for a stored encounter or API result.

Extraction findings use one schema (see FINDING_SCHEMA / validate_finding / check_findings):
  {"code": "E11.22", "status": "confirmed" | "negated" | "hypothetical" | "family_history",
   "present_on_admission": true | false,
   "span": {"start": 120, "end": 152, "text": "Type 2 diabetes with CKD"},
   "page_box": {"page": 2, "bbox": [72, 410, 300, 425]}}
Spans in the older attention-evidence format (just start/end/text) are still accepted by score_spans;
the schema validator derives their assertion status from the note context.
"""
from __future__ import annotations

import math
import re

from ..safety import span_context

OK = "affirmed"
# Codes whose meaning IS the past or the family: a historical or family span is the right evidence for them.
_HISTORY_CODES = ("Z85", "Z86", "Z87", "Z92", "I25.2", "Z95", "Z96", "Z98")
_FAMILY_CODES = ("Z80", "Z81", "Z82", "Z83", "Z84")

_STATUS_REASON = {
    "negated": "span is negated",
    "family": "span is about a family member, not the patient",
    "historical": "span is historical, not a condition documented today",
    "uncertain": "span is uncertain or ruled out",
    "invalid": "cited span is out of bounds or does not match the note",
}
_RANK = ("affirmed", "uncertain", "historical", "negated", "family", "invalid")
_LIMIT = "documentation check only; clinical correctness of each span needs coder-labelled data"

# Canonical extraction statuses. Legacy context statuses map onto them when a finding is built from a span.
FINDING_STATUSES = ("confirmed", "negated", "hypothetical", "family_history")
_LEGACY_TO_STATUS = {
    "affirmed": "confirmed",
    "historical": "confirmed",
    "negated": "negated",
    "uncertain": "hypothetical",
    "family": "family_history",
}

FINDING_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "ExtractionFinding",
    "type": "object",
    "required": ["code", "status", "present_on_admission", "span", "page_box"],
    "properties": {
        "code": {"type": "string", "minLength": 1},
        "status": {"type": "string", "enum": list(FINDING_STATUSES)},
        "present_on_admission": {"type": "boolean"},
        "span": {
            "type": "object",
            "required": ["start", "end"],
            "properties": {
                "start": {"type": "integer", "minimum": 0},
                "end": {"type": "integer", "minimum": 1},
                "text": {"type": "string"},
            },
        },
        "page_box": {
            "type": "object",
            "required": ["page", "bbox"],
            "properties": {
                "page": {"type": "integer", "minimum": 1},
                "bbox": {
                    "type": "array", "minItems": 4, "maxItems": 4,
                    "items": {"type": "number"},
                    "description": "[x0, y0, x1, y1] in the page's coordinate space",
                },
            },
        },
    },
}


def finding_status(value) -> str | None:
    """Canonical status for an extraction finding, or None when it is not one of the four allowed values."""
    if not isinstance(value, str):
        return None
    key = value.strip().lower().replace("-", "_").replace(" ", "_")
    return key if key in FINDING_STATUSES else None


def _bbox(value) -> list | None:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    out = []
    for v in value:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return None
        out.append(int(v) if isinstance(v, int) else float(v))
    if out[2] <= out[0] or out[3] <= out[1]:
        return None
    return out


def _normalize_finding(finding: dict, note: str | None = None, page_offsets: list[dict] | None = None) -> tuple[dict, list[str]]:
    errors: list[str] = []
    if not isinstance(finding, dict):
        return {}, ["finding must be an object"]

    code = finding.get("code")
    if not isinstance(code, str) or not code.strip():
        errors.append("code is required")
        code = ""
    else:
        code = code.strip().upper()

    raw_status = finding.get("status")
    status = finding_status(raw_status)
    if status is None:
        errors.append("status must be one of: " + ", ".join(FINDING_STATUSES))

    poa_keys = [k for k in ("present_on_admission", "poa") if k in finding]
    poa = None
    if not poa_keys:
        errors.append("present_on_admission flag is required")
    else:
        if len(poa_keys) == 2 and finding["present_on_admission"] != finding["poa"]:
            errors.append("present_on_admission and poa disagree")
        poa = finding[poa_keys[0]]
        if not isinstance(poa, bool):
            errors.append("present_on_admission must be true or false")
            poa = None

    span = finding.get("span") if isinstance(finding.get("span"), dict) else {}
    start = span.get("start", finding.get("start"))
    end = span.get("end", finding.get("end"))
    quoted = span.get("text", finding.get("text"))
    offsets_ok = isinstance(start, int) and not isinstance(start, bool) and isinstance(end, int) and not isinstance(end, bool)
    if not offsets_ok:
        errors.append("char span start and end must be integers")
        start = end = None
    elif start < 0 or end <= start:
        errors.append("char span must satisfy 0 <= start < end")
        offsets_ok = False
    if quoted is not None and not isinstance(quoted, str):
        errors.append("span text must be a string")
        quoted = None

    span_text = quoted
    if offsets_ok and note is not None:
        if not (0 <= start < end <= len(note)):
            errors.append("char span is out of bounds for the note")
            offsets_ok = False
        elif quoted is not None and note[start:end] != quoted:
            errors.append("char span text does not match the note at the stated offsets")
            offsets_ok = False
        elif quoted is None:
            span_text = note[start:end]
    elif offsets_ok and quoted is None:
        span_text = None

    raw_pb = finding.get("page_box")
    box_obj = raw_pb if isinstance(raw_pb, dict) else {}
    page = box_obj.get("page", finding.get("page"))
    bbox = _bbox(box_obj.get("bbox", box_obj.get("box",
                 raw_pb if isinstance(raw_pb, (list, tuple)) else finding.get("bbox", finding.get("box")))))
    page_ok = isinstance(page, int) and not isinstance(page, bool) and page >= 1
    if not page_ok:
        errors.append("page_box.page must be an integer >= 1")
        page = None
    if bbox is None:
        errors.append("page_box.bbox must be [x0, y0, x1, y1] with x1 > x0 and y1 > y0")
    if page_ok and offsets_ok and page_offsets:
        off = next((o for o in page_offsets if o.get("page") == page), None)
        if off is None:
            errors.append(f"page {page} is not in the source page offsets")
        elif start < off.get("start", 0) or end > off.get("end", len(note) if note is not None else end):
            errors.append("char span falls outside the stated page")

    norm = {
        "code": code,
        "status": status,
        "present_on_admission": poa,
        "span": {"start": start, "end": end, "text": span_text},
        "page_box": {"page": page, "bbox": bbox},
    }
    return norm, errors


def normalize_finding(finding: dict) -> dict:
    """Canonical extraction finding; raises ValueError with every schema problem."""
    norm, errors = _normalize_finding(finding)
    if errors:
        raise ValueError("; ".join(errors))
    return norm


def validate_finding(finding: dict, note: str | None = None, page_offsets: list[dict] | None = None) -> dict:
    """Check one extraction finding against the schema, the note text and (optionally) the page layout."""
    norm, errors = _normalize_finding(finding, note, page_offsets)
    return {"valid": not errors, "errors": errors, "finding": norm}


def _infer_poa(note: str, start: int, end: int, status: str) -> bool:
    if status in ("negated", "hypothetical", "family_history"):
        return False
    ls = note.rfind("\n", 0, start) + 1
    le = note.find("\n", end)
    le = len(note) if le < 0 else le
    around = note[ls:le].lower()
    if re.search(r"\b(hospital[- ]acquired|developed .{0,30}after admission|post-?op(?:erative)? day|"
                 r"not present on admission|poa:?\s*(?:n|no|false))\b", around):
        return False
    return True


def finding_from_span(note: str, code: str, span: dict, page_offsets: list[dict] | None = None) -> dict:
    """Build a canonical extraction finding from a legacy attention-evidence span."""
    start, end = span.get("start"), span.get("end")
    if isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, int) or not isinstance(end, int):
        raise ValueError("span needs integer start and end")
    ctx = span_context(note, start, end)
    status = _LEGACY_TO_STATUS.get(ctx["status"], "confirmed")
    poa = span.get("present_on_admission", span.get("poa"))
    if not isinstance(poa, bool):
        poa = _infer_poa(note, start, end, status)
    pb = span.get("page_box") if isinstance(span.get("page_box"), dict) else None
    if not pb:
        page = span.get("page")
        if page is None and page_offsets:
            off = next((o for o in page_offsets if o.get("start", 0) <= start < o.get("end", 0)), None)
            page = off.get("page") if off else None
        pb = {"page": page if page is not None else 1,
              "bbox": span.get("bbox") or span.get("box") or [start, 0, end, 1]}
    quoted = span.get("text")
    if quoted is None and 0 <= start < end <= len(note):
        quoted = note[start:end]
    out = {"code": code, "status": status, "present_on_admission": poa,
           "span": {"start": start, "end": end, "text": quoted}, "page_box": pb}
    keep = {k: v for k, v in span.items() if k not in ("code", "status", "present_on_admission", "poa", "span", "page_box",
                                                       "start", "end", "text", "page", "bbox", "box")}
    return {**keep, **out}


def check_finding(note: str, finding: dict, page_offsets: list[dict] | None = None) -> dict:
    """Validate one finding and check that its asserted status agrees with the note and supports its code."""
    res = validate_finding(finding, note, page_offsets)
    if not res["valid"]:
        return {**(finding if isinstance(finding, dict) else {}), "verdict": "invalid", "status": "invalid",
                "valid": False, "errors": res["errors"], "reasons": list(res["errors"])}
    norm = res["finding"]
    start, end = norm["span"]["start"], norm["span"]["end"]
    ctx = span_context(note, start, end)
    computed = _LEGACY_TO_STATUS.get(ctx["status"], "confirmed")
    declared = norm["status"]
    if declared != computed:
        reason = f"declared status {declared} does not match note context {computed}"
        return {**finding, **norm, "verdict": "unsupported", "valid": True, "context_status": computed,
                "section": ctx["section"], "errors": [], "reasons": [reason]}
    accepted = _accepts(norm["code"], ctx["status"])
    return {**finding, **norm, "verdict": "supported" if accepted else "unsupported", "valid": True,
            "context_status": computed, "section": ctx["section"], "errors": [],
            "reasons": [] if accepted else [_STATUS_REASON.get(ctx["status"], ctx["status"])]}


def check_findings(note: str, findings: list[dict], page_offsets: list[dict] | None = None) -> dict:
    """Validate and score a list of extraction findings; returns per-finding verdicts and aggregate rates."""
    items = [check_finding(note, f, page_offsets) for f in (findings or [])]

    def rate(v: str):
        return sum(x["verdict"] == v for x in items) / len(items) if items else None

    return {"findings": items, "n": len(items), "supported_rate": rate("supported"),
            "unsupported_rate": rate("unsupported"), "invalid_rate": rate("invalid"),
            "schema": "extraction-finding-v1", "limit": _LIMIT}


def _accepts(code: str, status: str) -> bool:
    if status == OK:
        return True
    if status == "historical":
        return code.startswith(_HISTORY_CODES)
    if status == "family":
        return code.startswith(_FAMILY_CODES)
    return False


def _finding_like(s: dict) -> bool:
    if any(k in s for k in ("present_on_admission", "poa", "page_box", "page", "bbox", "box")):
        return True
    raw = s.get("status")
    return raw in FINDING_STATUSES


def _check_span(text: str, code: str, s: dict, page_offsets: list[dict] | None = None) -> tuple[dict, bool, str, str]:
    if _finding_like(s):
        res = validate_finding({**s, "code": code}, text, page_offsets)
        if not res["valid"]:
            return {**s, "verdict": "invalid", "status": "invalid", "valid": False,
                    "errors": res["errors"]}, False, "invalid", "; ".join(res["errors"])
        norm = res["finding"]
        st, en = norm["span"]["start"], norm["span"]["end"]
        ctx = span_context(text, st, en)
        computed = _LEGACY_TO_STATUS.get(ctx["status"], "confirmed")
        if norm["status"] != computed:
            reason = f"declared status {norm['status']} does not match note context {computed}"
            return {**s, **norm, "verdict": "status_mismatch", "status": "invalid", "valid": True,
                    "finding_status": norm["status"], "context_status": computed,
                    "errors": []}, False, "invalid", reason
        accepted = _accepts(code, ctx["status"])
        return {
            **s, **norm, "finding_status": norm["status"], "context_status": computed,
            "verdict": "supports" if accepted else ctx["status"],
            "status": ctx["status"], "section": ctx["section"], "valid": True,
        }, accepted, ctx["status"], "" if accepted else _STATUS_REASON.get(ctx["status"], ctx["status"])
    st, en, quoted = s.get("start"), s.get("end"), s.get("text")
    if not isinstance(st, int) or not isinstance(en, int) or not (0 <= st < en <= len(text)) or (quoted is not None and text[st:en] != quoted):
        return {**s, "verdict": "span_mismatch", "status": "invalid", "valid": False}, False, "invalid", "cited span is out of bounds or does not match the note at the stated offsets"
    ctx = span_context(text, st, en)
    status, section = ctx["status"], ctx["section"]
    accepted = _accepts(code, status)
    return {
        **s, "text": quoted if quoted is not None else text[st:en],
        "verdict": "supports" if accepted else status,
        "status": status, "section": section, "valid": True,
    }, accepted, status, "" if accepted else _STATUS_REASON.get(status, status)


def check_code(text: str, code: str, spans: list[dict], page_offsets: list[dict] | None = None) -> dict:
    if not spans:
        return {"code": code, "verdict": "no_evidence", "status": "missing", "spans": [],
                "reasons": ["no evidence span cited"]}
    out, reasons = [], []
    for s in spans:
        item, accepted, status, reason = _check_span(text, code, s, page_offsets)
        out.append(item)
        if reason and reason not in reasons:
            reasons.append(reason)
    ok = any(x["verdict"] == "supports" for x in out)
    if ok:
        status = "affirmed"
    else:
        statuses = [x.get("status", "invalid") for x in out]
        status = min(statuses, key=lambda x: _RANK.index(x) if x in _RANK else 99) if statuses else "missing"
    return {"code": code, "verdict": "supported" if ok else "unsupported", "status": status,
            "spans": out, "reasons": reasons}


def score_spans(encounter, codes=None, page_offsets=None):
    """Score cited spans. With a note string return a summary dict; with an encounter/result return a list."""
    if isinstance(encounter, str):
        text = encounter
        items = codes or []
        per = []
        for c in items:
            if isinstance(c, dict):
                code = c.get("code")
                spans = c.get("evidence") or []
            else:
                code, spans = str(c), []
            if not code:
                continue
            res = check_code(text, code, spans, page_offsets)
            per.append({"code": res["code"], "verdict": res["verdict"], "status": res["status"], "spans": res["spans"]})
        n = len(per)
        rate = lambda v: sum(p["verdict"] == v for p in per) / n if n else None  # noqa: E731
        return {"codes": per, "n": n, "supported_rate": rate("supported"),
                "unsupported_rate": rate("unsupported"), "no_evidence_rate": rate("no_evidence"), "limit": _LIMIT}

    if isinstance(encounter, dict):
        text = encounter.get("text") or encounter.get("note") or ""
        container = encounter
    else:
        text = getattr(encounter, "text", "") or ""
        container = None
    offsets = page_offsets if page_offsets is not None else (container.get("page_offsets") if container else None)
    ordered, explicit = [], {}
    if isinstance(codes, list) and codes and isinstance(codes[0], dict):
        for c in codes:
            code = c.get("code")
            if not code:
                continue
            ordered.append(code)
            explicit[code] = list(c.get("evidence") or [])
    elif isinstance(codes, list):
        ordered = [str(c) for c in codes]
    if not ordered and container:
        ordered = [str(c) for c in container.get("codes") or []]
    ev: dict[str, list[dict]] = {}
    if container:
        if isinstance(container.get("evidence"), dict):
            ev.update({str(k): list(v) for k, v in container["evidence"].items()})
        result = container.get("result") or {}
        for c in result.get("codes") or []:
            ev[str(c.get("code"))] = list(c.get("evidence") or [])
    for code in ordered:
        if code in explicit:
            ev[code] = explicit[code]
    if not ordered:
        ordered = sorted(ev)
    out = []
    for code in ordered:
        res = check_code(text, code, ev.get(code, []) or [], offsets)
        verdict = "supported" if res["verdict"] == "supported" else "unsupported"
        spans = [{**s, "verdict": s.get("verdict")} for s in res["spans"]]
        out.append({"code": code, "verdict": verdict, "status": res["status"], "spans": spans,
                    "reasons": res["reasons"]})
    return out


def score_set(pipe, texts: list[str]) -> dict:
    """Run the pipeline on notes and aggregate evidence verdicts over every billed code."""
    tally: dict[str, int] = {}
    for t in texts:
        r = pipe.code(t)
        for p in score_spans(t, r["codes"])["codes"]:
            tally[p["verdict"]] = tally.get(p["verdict"], 0) + 1
    n = sum(tally.values())
    return {"codes_checked": n, "verdicts": tally, "supported_rate": tally.get("supported", 0) / n if n else None}
