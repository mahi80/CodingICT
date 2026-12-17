"""Office E/M leveling by medical decision making (MDM).

Implements a simplified version of the 2021+ office/outpatient MDM table:
the visit level is set by 2 of 3 elements (problems, data, risk), i.e. the
median of the three element levels.

`extract_mdm` reads the elements back out of note text. It is the symbolic
half of E/M coding: deterministic, explainable and auditable line by line.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .codes import EM_BY_MDM, MDM_ORDER


@dataclass(frozen=True)
class Problem:
    kind: str  # "chronic" | "acute"
    status: str  # "stable" | "worsening" | "severe" | "acute"


def _problems_level(problems: list[Problem]) -> str:
    if any(p.status == "severe" for p in problems):
        return "high"
    chronic = [p for p in problems if p.kind == "chronic"]
    if any(p.status == "worsening" for p in chronic) or len(chronic) >= 2:
        return "moderate"
    if problems:
        return "low"
    return "straightforward"


def _data_level(n_items: int, historian: bool) -> str:
    if n_items >= 3 and historian:
        return "high"
    if n_items >= 3:
        return "moderate"
    if n_items >= 2 or historian:
        return "low"
    return "straightforward"


def _risk_level(rx: bool, otc: bool, hospital: bool) -> str:
    if hospital:
        return "high"
    if rx:
        return "moderate"
    if otc:
        return "low"
    return "straightforward"


def mdm_level(problems: list[Problem], n_data_items: int, independent_historian: bool,
              rx: bool, otc: bool, hospital: bool) -> dict:
    elems = {
        "problems": _problems_level(problems),
        "data": _data_level(n_data_items, independent_historian),
        "risk": _risk_level(rx, otc, hospital),
    }
    ranks = sorted(MDM_ORDER.index(v) for v in elems.values())
    return {**elems, "level": MDM_ORDER[ranks[1]]}  # 2 of 3 elements = median


def em_code(patient_type: str, level: str) -> str:
    return EM_BY_MDM[(patient_type, level)]


# --------------------------------------------------------------------------- text extraction

_WORSE = re.compile(r"\b(worsening|not at goal|uncontrolled|progressing|exacerbation)\b", re.I)
_NEG_WORSE = re.compile(r"\bnot (worsening|uncontrolled|progressing)\b", re.I)
_SEVERE = re.compile(r"\bsevere exacerbation\b", re.I)
_ACUTE = re.compile(r"\buncomplicated\b", re.I)
_UNCERTAIN = re.compile(r"^\d+\.\s*(rule out|possible|suspected|probable|cannot exclude)\b", re.I)
_NON_PROBLEM = re.compile(r"(vaccine|preventive examination)", re.I)
# MDM risk counts prescription drug management only when therapy changes: starting, stopping,
# increasing or decreasing a drug (or adding a new one). Continuing or refilling an unchanged
# prescription is not, by itself, prescription drug management (CMS 2021 E/M office visit FAQ).
_RX = re.compile(r"\b(increase[sd]?|start(?:ed|ing)?|decrease[sd]?|discontinu(?:e|ed|ing)|"
                 r"initiat(?:e|ed|ing)|begin|began|titrat(?:e|ed|ing)|switch(?:ed|ing)?|add(?:ed)?)\b", re.I)
_OTC = re.compile(r"\bOTC\b")
_HOSPITAL = re.compile(r"hospital admission|hospitalization", re.I)


def _section(text: str, header: str) -> str:
    m = re.search(rf"^{header}:(.*?)(?=^[A-Z][A-Z /]+:|\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else ""


def patient_type(text: str) -> str | None:
    """'new', 'established', or None for a preventive visit (no office E/M)."""
    first = text.split("\n", 1)[0].lower()
    if "preventive" in first or "annual" in first:
        return None
    return "new" if "new patient" in first else "established"


def extract_mdm(text: str) -> dict:
    ap = _section(text, "ASSESSMENT AND PLAN")
    problems: list[Problem] = []
    evidence: list[str] = []
    rx = otc = hospital = False
    for line in ap.splitlines():
        line = line.strip()
        if not re.match(r"^\d+\.", line):
            continue
        if _UNCERTAIN.match(line) or _NON_PROBLEM.search(line):
            continue
        if _SEVERE.search(line):
            st = "severe"
        elif _WORSE.search(line) and not _NEG_WORSE.search(line):
            st = "worsening"
        elif _ACUTE.search(line):
            st = "acute"
        else:
            st = "stable"
        problems.append(Problem(kind="acute" if st == "acute" else "chronic", status=st))
        evidence.append(f"{line.split(' - ')[0]} -> {st}")
        rx |= bool(_RX.search(line))
        otc |= bool(_OTC.search(line))
        hospital |= bool(_HOSPITAL.search(line))

    data = _section(text, "DATA")
    sentences = [s for s in re.split(r"(?<=\.)\s+", data) if s.strip()]
    historian = any("historian" in s.lower() for s in sentences)
    n_items = sum(1 for s in sentences if "historian" not in s.lower())

    result = mdm_level(problems, n_items, historian, rx=rx, otc=otc, hospital=hospital)
    result["detail"] = {
        "problems_addressed": evidence,
        "data_items": n_items,
        "independent_historian": historian,
        "prescription_management": rx,
        "otc_only": otc and not rx,
        "hospitalization_discussed": hospital,
    }
    return result


def assign_em(text: str) -> tuple[str | None, dict]:
    pt = patient_type(text)
    mdm = extract_mdm(text)
    if pt is None:
        return None, mdm
    return em_code(pt, mdm["level"]), mdm
