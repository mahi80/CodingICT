"""Re-verify one auto-coded, finalized encounter with the deterministic rules. Hard findings mean the claim should not
have gone out without a person; soft ones are worth a look."""
from __future__ import annotations

from ..intelligence import tools
from ..intelligence.orchestrator import _rule_spans
from ..intelligence.schemas import ToolError
from ..intelligence.trace import Trace
from ..router import code_family

ALL = {"read", "encounters:write"}


def _run(name: str, payload: dict, market: str):
    try:
        return tools.run(name, payload, permissions=ALL, market=market, trace=Trace("assurance", "assurance")).model_dump(), None
    except ToolError as e:
        return None, f"{e.kind}: {e}"


def _f(rule: str, severity: str, code: str | None, detail: str) -> dict:
    return {"rule": rule, "severity": severity, "code": code, "family": code_family(code) if code else None,
            "detail": detail}


def reverify(view: dict, date_of_service: str | None, market: str, root=None) -> list[dict]:
    text = view.get("text") or ""
    r = view.get("result") or {}
    claim = view.get("claim") or {}
    billed = [d["code"] for d in claim.get("icd10") or [] if isinstance(d, dict) and d.get("code")]
    by_code = {c["code"]: c for c in r.get("codes") or [] if isinstance(c, dict) and c.get("code")}
    out: list[dict] = []
    for code in billed:
        if market == "US" and date_of_service:
            v, err = _run("code_validity", {"code": code, "date_of_service": date_of_service}, market)
            if err:
                out.append(_f("check_failed", "soft", code, f"code_validity could not run ({err})"))
            elif v["valid"] is False:
                out.append(_f("invalid_on_date", "hard", code, f"not valid on {date_of_service} ({v['edition']})"))
        c = by_code.get(code, {})
        spans = c.get("evidence") or _rule_spans(text, c or {"code": code})
        if c.get("source") == "rule" and not spans:
            continue  # added by a guideline rule from other coded facts
        v, err = _run("evidence_check", {"text": text, "code": code, "spans": spans}, market)
        if err:
            out.append(_f("check_failed", "soft", code, f"evidence_check could not run ({err})"))
        elif v["verdict"] != "supported":
            st = v["status"]
            rule = "unsupported" if st not in ("negated", "family", "historical", "uncertain") else st
            out.append(_f(rule, "hard", code, f"auto-coded but the note text is {st if rule != 'unsupported' else 'missing'}"))
    if billed and market == "US":
        g, err = _run("documentation_gap_detector", {"note": text, "codes": [
            {"code": k, "evidence": (by_code.get(k) or {}).get("evidence") or []} for k in billed]}, market)
        for gap in (g or {}).get("gaps", []):
            if gap["severity"] == "query":
                fam_code = gap["code"].split("+")[0]
                out.append(_f("documentation_gap", "soft", fam_code, f"{gap['kind']}: {gap['detail']}"))
    if root is not None and billed:
        # The hold gate should make this impossible; assurance checks it independently all the same.
        from .. import customer_config
        for h in customer_config.holds(root, view.get("customer_config"), billed, text):
            first = (h.get("matched") or [None])[0] if h.get("record") else None
            out.append(_f("convention_bypassed", "hard", first if first in billed else None,
                          "auto-coded although " + h["reason"]))
    standing = (((r.get("llm") or {}).get("verification") or {}).get("standing")) or []
    if standing:
        out.append(_f("llm_objection_unresolved", "hard", None, "auto-coded with AI objections no rule settled: "
                      + ", ".join(standing)))
    em = (claim.get("em") or {}).get("code") if isinstance(claim.get("em"), dict) else None
    if em and text:
        from ..pipeline import CodingPipeline
        level, _ = CodingPipeline.level_em(text)
        if level and level != em:
            out.append(_f("em_mismatch", "soft", None, f"billed {em}; the note's decision-making supports {level}"))
    return out
