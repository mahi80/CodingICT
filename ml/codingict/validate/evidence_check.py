"""Evidence correctness, not coverage. For every billed code: does it cite a span, does the span really sit at those
offsets in this note, and is it an affirmed, current statement about this patient (not negated, family, historical or
uncertain)? A code whose every span fails is "unsupported"; a code with no span at all is "no_evidence".

This checks the documentation side only. Whether the span means that code clinically still needs a coder or a
labelled set; the report says so rather than claiming it.
"""
from __future__ import annotations

from ..safety import span_context

OK = "affirmed"
# Codes whose meaning IS the past or the family: a historical or family span is the right evidence for them.
_HISTORY_CODES = ("Z85", "Z86", "Z87", "Z92", "I25.2", "Z95", "Z96", "Z98")
_FAMILY_CODES = ("Z80", "Z81", "Z82", "Z83", "Z84")


def _accepts(code: str, status: str) -> bool:
    if status == OK:
        return True
    if status == "historical":
        return code.startswith(_HISTORY_CODES)
    if status == "family":
        return code.startswith(_FAMILY_CODES)
    return False


def check_code(text: str, code: str, spans: list[dict]) -> dict:
    if not spans:
        return {"code": code, "verdict": "no_evidence", "spans": []}
    out = []
    for s in spans:
        st, en, quoted = s.get("start"), s.get("end"), s.get("text")
        if not isinstance(st, int) or not isinstance(en, int) or not (0 <= st < en <= len(text)) or text[st:en] != quoted:
            out.append({**s, "verdict": "span_mismatch"})
            continue
        ctx = span_context(text, st, en)
        out.append({**s, "verdict": "supports" if _accepts(code, ctx["status"]) else ctx["status"], "section": ctx["section"]})
    ok = any(x["verdict"] == "supports" for x in out)
    return {"code": code, "verdict": "supported" if ok else "unsupported", "spans": out}


def score_spans(text: str, codes: list[dict]) -> dict:
    """codes: API-shaped [{code, evidence:[{start,end,text}]}]. Returns per-code verdicts and rates."""
    per = [check_code(text, c["code"], c.get("evidence") or []) for c in codes]
    n = len(per)
    rate = lambda v: sum(p["verdict"] == v for p in per) / n if n else None  # noqa: E731
    return {"codes": per, "n": n, "supported_rate": rate("supported"), "unsupported_rate": rate("unsupported"),
            "no_evidence_rate": rate("no_evidence"),
            "limit": "documentation check only; clinical correctness of each span needs coder-labelled data"}


def score_set(pipe, texts: list[str]) -> dict:
    """Run the pipeline on notes and aggregate evidence verdicts over every billed code."""
    tally: dict[str, int] = {}
    for t in texts:
        r = pipe.code(t)
        for p in score_spans(t, r["codes"])["codes"]:
            tally[p["verdict"]] = tally.get(p["verdict"], 0) + 1
    n = sum(tally.values())
    return {"codes_checked": n, "verdicts": tally, "supported_rate": tally.get("supported", 0) / n if n else None}
