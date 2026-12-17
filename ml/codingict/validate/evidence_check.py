"""Evidence correctness per coded span: cited text must match, be affirmed and be about the patient.

Two call shapes are supported:
  * score_spans(note_text, [{"code": ..., "evidence": [...]}, ...]) -> summary dict with per-code verdicts and rates.
  * score_spans(encounter_or_result, codes) -> list of per-code verdicts for a stored encounter or API result.
"""
from __future__ import annotations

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


def _accepts(code: str, status: str) -> bool:
    if status == OK:
        return True
    if status == "historical":
        return code.startswith(_HISTORY_CODES)
    if status == "family":
        return code.startswith(_FAMILY_CODES)
    return False


def _check_span(text: str, code: str, s: dict) -> tuple[dict, bool, str, str]:
    st, en, quoted = s.get("start"), s.get("end"), s.get("text")
    if not isinstance(st, int) or not isinstance(en, int) or not (0 <= st < en <= len(text)) or (quoted is not None and text[st:en] != quoted):
        return {**s, "verdict": "span_mismatch", "status": "invalid", "valid": False}, False, "invalid", "cited span is out of bounds or does not match the note at the stated offsets"
    if quoted is None and text[st:en] != "":
        pass
    ctx = span_context(text, st, en)
    status, section = ctx["status"], ctx["section"]
    accepted = _accepts(code, status)
    return {
        **s, "text": quoted if quoted is not None else text[st:en],
        "verdict": "supports" if accepted else status,
        "status": status, "section": section, "valid": True,
    }, accepted, status, "" if accepted else _STATUS_REASON.get(status, status)


def check_code(text: str, code: str, spans: list[dict]) -> dict:
    if not spans:
        return {"code": code, "verdict": "no_evidence", "status": "missing", "spans": [],
                "reasons": ["no evidence span cited"]}
    out, reasons = [], []
    for s in spans:
        item, accepted, status, reason = _check_span(text, code, s)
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


def score_spans(encounter, codes=None):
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
            res = check_code(text, code, spans)
            per.append({"code": res["code"], "verdict": res["verdict"], "spans": res["spans"]})
        n = len(per)
        rate = lambda v: sum(p["verdict"] == v for p in per) / n if n else None  # noqa: E731
        return {"codes": per, "n": n, "supported_rate": rate("supported"),
                "unsupported_rate": rate("unsupported"), "no_evidence_rate": rate("no_evidence"), "limit": _LIMIT}

    if isinstance(encounter, dict):
        text = encounter.get("text") or encounter.get("note") or ""
    else:
        text = getattr(encounter, "text", "") or ""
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
    container = encounter if isinstance(encounter, dict) else None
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
        res = check_code(text, code, ev.get(code, []) or [])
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
