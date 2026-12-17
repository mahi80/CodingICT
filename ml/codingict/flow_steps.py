"""Extra flow steps, kept out of flow.py so that file stays small.

Both steps sit after the guideline rules and branch like the validation gate: the 'exception' path goes to
human review with the reason written on the claim. They never change codes.
"""
from __future__ import annotations

import re

from . import refdata
from .flow import Ctx, Field_, _present, node

_VOWEL = re.compile(r"[aeiouy]", re.I)
_TOKEN = re.compile(r"\S+")


def text_quality(text: str) -> dict:
    """Cheap read-quality signals for note text, useful when it came from OCR or a bad export.

    The score is the share of tokens that look like words; it is a heuristic, not a clinical judgement.
    """
    t = text or ""
    n = len(t.strip())
    toks = _TOKEN.findall(t)
    alpha = sum(c.isalpha() or c.isspace() for c in t) / max(len(t), 1)
    wordlike = 0
    for w in toks:
        core = w.strip(".,;:()[]{}\"'-/")
        if core.isdigit() or re.fullmatch(r"[A-Za-z]\d{1,2}(\.\d{1,4})?", core):
            wordlike += 1  # numbers and ICD-like tokens are normal in a chart
        elif len(core) >= 2 and core.isalpha() and (_VOWEL.search(core) or core.isupper()):
            wordlike += 1
    ratio = wordlike / max(len(toks), 1)
    return {"chars": n, "tokens": len(toks), "alpha_share": round(alpha, 3), "wordlike_share": round(ratio, 3)}


@node("gate.doc_quality", "Document quality gate", "logic",
      "Checks that the note text is readable: long enough, mostly words, not scanner noise. Unreadable text goes "
      "down the 'poor' path to a coder instead of being coded on guesses. It reads the text only; the upload "
      "screen shows the scan's own confidence.",
      outputs=["ok", "poor"],
      fields=[Field_("min_chars", "Minimum characters", "number", 60),
              Field_("min_wordlike", "Minimum share of word-like tokens", "number", 0.6)],
      requires=["codes"])
def _gate_doc_quality(s, cfg, ctx: Ctx):
    q = text_quality(s.get("text") or "")
    why = []
    if q["chars"] < float(cfg.get("min_chars", 60)):
        why.append(f"only {q['chars']} characters of text")
    if q["wordlike_share"] < float(cfg.get("min_wordlike", 0.6)):
        why.append(f"{round(q['wordlike_share'] * 100)}% of the text looks like words")
    out = {"outputs": {"doc_quality": {**q, "ok": not why}}}
    if why:
        result = dict(s.get("result") or _present(s, ctx))
        result.update(decision="review", reasons=list(result.get("reasons") or []) +
                      ["Document quality: " + "; ".join(why) + ". Check the source."])
        out.update(result=result, _port="poor")
    else:
        out["_port"] = "ok"
    return out


@node("lookup.icd10cm", "Code lookup (ICD-10-CM)", "logic",
      "Checks every proposed diagnosis code against the full CMS ICD-10-CM release loaded on the server: the code "
      "must exist and be billable. Codes the release does not have go to a coder. If no release is loaded the step "
      "passes and records that it could not check.",
      outputs=["pass", "exception"], requires=["codes"])
def _lookup_icd10cm(s, cfg, ctx: Ctx):
    year, table = refdata.icd10cm()
    codes = list((s.get("rules") or {}).get("codes") or [])
    if not table:
        return {"outputs": {"code_lookup": {"checked": False, "reason": "no ICD-10-CM release loaded"}}, "_port": "pass"}
    bad = []
    for c in codes:
        code = c["code"] if isinstance(c, dict) else str(c)
        row = table.get(code)
        if row is None:
            bad.append(f"{code} is not in ICD-10-CM {year}")
        elif not row["billable"]:
            bad.append(f"{code} is not billable (needs more digits)")
    out = {"outputs": {"code_lookup": {"checked": True, "release": year, "codes": len(codes), "problems": bad}}}
    if bad:
        result = dict(s.get("result") or _present(s, ctx))
        result.update(decision="review", reasons=list(result.get("reasons") or []) + ["Code lookup: " + "; ".join(bad)])
        out.update(result=result, _port="exception")
    else:
        out["_port"] = "pass"
    return out


@node("lookup.cpt", "Service code check (CPT/E/M)", "logic",
      "Checks the E/M service code. Office-visit E/M codes are built in. For any other CPT code the step needs your "
      "own licensed CPT file (data/reference/cpt/cpt.tsv); without it, unknown codes pass with a note.",
      outputs=["pass", "exception"], requires=["codes"])
def _lookup_cpt(s, cfg, ctx: Ctx):
    from . import cptdata
    em = s.get("em")
    ok = cptdata.is_valid(em) if em else True
    out = {"outputs": {"service_code": {"code": em, "valid": ok, "licensed_file": cptdata.status()["licensed_file_loaded"]}}}
    if ok is False:
        result = dict(s.get("result") or _present(s, ctx))
        result.update(decision="review", reasons=list(result.get("reasons") or []) + [f"Service code {em} is not in the loaded CPT file."])
        out.update(result=result, _port="exception")
    else:
        out["_port"] = "pass"
    return out
