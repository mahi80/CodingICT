"""Pre-bill claim edits: a versioned, deterministic, explainable rule engine.

Coding answers "what does the note support?". Claim edits answer "will this claim be
accepted as built?" - the provider-side pre-submission check (denial prevention) and,
with payer packs, the payer-side policy check. They are kept apart from the model on
purpose: an edit is a written rule with a source, an effective-date window and a payer
scope, never a learned weight, so the same claim on the same date of service always
gets the same answer and any past decision can be replayed.

Packs:
  core            ICD-10-CM / E/M structural edits that apply to every payer
  ncci-<quarter>  real CMS NCCI practitioner PTP pairs and MUE unit limits (see ncci.py),
                  version = the quarter (e.g. 2026Q4), in force for that quarter's dates of
                  service; loaded only when scripts/fetch_ncci.py has fetched the tables
  demo-payer-a    illustrative policy for a fictional payer (effective 2027-01-01)
  demo-payer-b    illustrative policy for a fictional payer

Real NCCI/MUE data replaced the one demo rule it covers (immunization administration with
an office E/M, now the NCCI PTP pairs 90471-90474 x 99202-99215 in the ncci pack). The
remaining demo rules have no counterpart in those tables, so they stay made up to show the
mechanism (scope, dates, versioning). They are not any real payer's policy; other real packs
come from contracts and companion guides and need clinical and legal review.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import inspect
import json
import re
from dataclasses import dataclass, field
from typing import Callable

from .codes import ICD10
from .safety import CODE_SET, ICD_FORMAT


@dataclass
class ClaimCtx:
    codes: list[str]
    em: str | None
    text: str = ""
    dos: dt.date = field(default_factory=dt.date.today)
    age: int | None = None
    sex: str | None = None
    visit: str | None = None  # new | established
    procedures: list[str] = field(default_factory=list)  # other billed procedure/HCPCS codes
    units: dict[str, int] = field(default_factory=dict)  # billed units by code (default: one per occurrence)


@dataclass(frozen=True)
class Edit:
    id: str
    title: str
    severity: str  # deny: claim will be rejected as built | review: likely denial or audit risk
    source: str
    check: Callable[[ClaimCtx], list[str]]
    effective_from: str | None = None
    effective_to: str | None = None

    def active(self, dos: dt.date) -> bool:
        if self.effective_from and dos < dt.date.fromisoformat(self.effective_from):
            return False
        return not (self.effective_to and dos > dt.date.fromisoformat(self.effective_to))


@dataclass(frozen=True)
class Pack:
    id: str
    name: str
    scope: str
    edits: tuple[Edit, ...]
    version_label: str | None = None  # published release label (e.g. an NCCI quarter); else content hash

    @property
    def version(self) -> str:
        """The release label, or a content hash that changes whenever a rule, its dates, severity or logic changes."""
        if self.version_label:
            return self.version_label
        blob = json.dumps([[e.id, e.severity, e.effective_from, e.effective_to, e.source,
                            inspect.getsource(e.check)] for e in self.edits])
        return hashlib.sha256(blob.encode()).hexdigest()[:12]


# --------------------------------------------------------------------------- helpers

_STATUS_ONLY = ("Z68.", "Z79.")  # BMI and long-term drug use: reportable only as secondary codes
_T2DM = {"E11.9", "E11.65", "E11.21", "E11.29", "E11.40", "E11.42", "E11.319", "E11.22"}
_T1DM = {"E10.9", "E10.65"}
_DIABETES = _T2DM | _T1DM | {"E13.9", "E09.9"}
_WEIGHT_DX = {"E66.9", "E66.01", "E66.3"}
_EXCLUDES1 = [
    (_T1DM, _T2DM | {"E13.9", "E09.9"}, "type 1 and type 2 diabetes"),
    ({"R73.03", "R73.9"}, _DIABETES, "prediabetes/hyperglycemia and diabetes"),
    ({"F32.A"}, {"F33.1"}, "unspecified depression and recurrent major depressive disorder"),
    ({"M17.0"}, {"M17.10", "M17.11", "M17.12"}, "bilateral and unilateral knee osteoarthritis"),
    ({"M17.10"}, {"M17.11", "M17.12"}, "unspecified and specified knee"),
    ({"M16.0"}, {"M16.10", "M16.11", "M16.12"}, "bilateral and unilateral hip osteoarthritis"),
    ({"M16.10"}, {"M16.11", "M16.12"}, "unspecified and specified hip"),
    ({"Z00.00"}, {"Z00.01"}, "preventive exam with and without abnormal findings"),
    ({"I10"}, {"I11.0", "I12.9", "I13.0"}, "essential and hypertensive heart/kidney disease"),
]
_RESP_DX = {
    "J00", "J01.00", "J01.90", "J02.9", "J03.90", "J04.0", "J06.9", "J12.9", "J18.9", "J20.9", "J22",
    "J30.9", "J31.0", "J32.9", "J35.01", "J40", "J42", "J43.9", "J44.0", "J44.1", "J44.9",
    "J45.20", "J45.30", "J45.40", "J45.50", "J45.901", "J45.909", "J47.9", "J84.10",
}
_INTEGRAL = [  # sign/symptom routinely part of a definitive diagnosis on the same claim
    ("R05.9", _RESP_DX),
    ("M25.561", {"M17.11", "M17.0"}),
    ("M25.562", {"M17.12", "M17.0"}),
    ("M25.511", {"M19.011", "M75.41"}),
    ("M25.512", {"M19.012", "M75.42"}),
    ("M25.519", {"M75.40", "M75.100"}),
    ("M25.551", {"M16.11", "M16.0"}),
    ("M25.552", {"M16.12", "M16.0"}),
]
_AGE = re.compile(r"\b(\d{1,3})[- ]year[- ]old\s+(male|female|man|woman)?", re.I)


def claim_context(codes: list[str], em: str | None, text: str = "", dos: str | dt.date | None = None,
                  procedures: list[str] | None = None, units: dict[str, int] | None = None) -> ClaimCtx:
    m = _AGE.search(text or "")
    sex = None
    if m and m.group(2):
        sex = "male" if m.group(2).lower() in ("male", "man") else "female"
    low = (text or "").lower()
    visit = "new" if "new patient" in low else "established" if "established patient" in low else None
    if isinstance(dos, str) and dos:
        dos = dt.date.fromisoformat(dos[:10])
    clean_units = {str(k).strip().upper(): int(v) for k, v in (units or {}).items()
                   if str(k).strip() and isinstance(v, int) and not isinstance(v, bool) and v >= 0}
    return ClaimCtx(codes=list(codes), em=em, text=text or "", dos=dos or dt.date.today(),
                    age=int(m.group(1)) if m else None, sex=sex, visit=visit,
                    procedures=[str(p).strip() for p in (procedures or []) if str(p).strip()], units=clean_units)


# --------------------------------------------------------------------------- core edits

def _has_dx(c: ClaimCtx):
    return [] if c.codes else ["The claim has no diagnosis code"]


def _valid_for_dos(c: ClaimCtx):
    out = [f"{x} is not a valid ICD-10-CM code format" for x in c.codes if not ICD_FORMAT.match(x)]
    out += [f"{x} is not in the loaded code set ({CODE_SET['release']})" for x in c.codes
            if ICD_FORMAT.match(x) and x not in ICD10]
    start = dt.date.fromisoformat(CODE_SET["effective_from"])
    if c.dos < start:
        out.append(f"Date of service {c.dos} is before the loaded release takes effect ({start}); "
                   "code with the release in effect on that date")
    return out


def _first_listed(c: ClaimCtx):
    if c.codes and c.codes[0].startswith(_STATUS_ONLY):
        return [f"{c.codes[0]} may only be reported as a secondary diagnosis"]
    return []


def _excludes1(c: ClaimCtx):
    s = set(c.codes)
    return [f"{sorted(s & a)[0]} with {', '.join(sorted(s & b))}: Excludes1 ({why})"
            for a, b, why in _EXCLUDES1 if s & a and s & b]


def _integral(c: ClaimCtx):
    s = set(c.codes)
    return [f"{sym} is integral to {', '.join(sorted(s & dx))}; report the definitive diagnosis only"
            for sym, dx in _INTEGRAL if sym in s and s & dx]


def _specificity(c: ClaimCtx):
    low, out = c.text.lower(), []
    if "N18.30" in c.codes and re.search(r"\b(3a|3b|stage 3 ?[ab])\b", low):
        out.append("N18.30 (CKD stage 3 unspecified) billed, but the note documents stage 3a/3b")
    if "M17.10" in c.codes and re.search(r"\b(right|left) knee\b", low):
        out.append("M17.10 (unspecified knee) billed, but the note documents laterality")
    if "M16.10" in c.codes and re.search(r"\b(right|left) hip\b", low):
        out.append("M16.10 (unspecified hip) billed, but the note documents laterality")
    return out


def _preventive_plus_em(c: ClaimCtx):
    if c.em and {"Z00.00", "Z00.01"} & set(c.codes):
        return [f"Preventive exam and office E/M {c.em} on one claim: the problem-oriented service must be "
                "separately documented and identified (modifier 25)"]
    return []


def _adult_only(c: ClaimCtx):
    if c.age is None or c.age >= 18:
        return []
    return [f"{x} is an adult code; patient age {c.age}" for x in c.codes if x.startswith(("Z00.0", "Z68.3", "Z68.4"))]


def _top_em_support(c: ClaimCtx):
    reportable = [x for x in c.codes if not x.startswith(("Z68.", "Z79.", "Z00.", "Z23"))]
    if c.em in ("99205", "99215") and len(reportable) < 2:
        return [f"E/M {c.em} (high MDM) with {len(reportable)} reportable problem(s): documentation must support high MDM"]
    return []


def _visit_type(c: ClaimCtx):
    if c.em and c.visit:
        new = c.em.startswith("9920")
        if new != (c.visit == "new"):
            kind = "a new-patient" if new else "an established-patient"
            return [f"E/M {c.em} is {kind} code but the note documents a{'n' if c.visit == 'established' else ''} "
                    f"{c.visit} patient visit"]
    return []


# --------------------------------------------------------------------------- illustrative payer edits

def _a_bmi_with_weight_dx(c: ClaimCtx):
    if any(x.startswith(("Z68.3", "Z68.4")) for x in c.codes) and not (_WEIGHT_DX & set(c.codes)):
        return ["Demo Payer A: a BMI code is payable only with a weight-related diagnosis on the claim"]
    return []


def _b_prepay_review(c: ClaimCtx):
    if c.em in ("99205", "99215"):
        return [f"Demo Payer B: E/M {c.em} is selected for prepayment record review"]
    return []


CODE_SET_START = CODE_SET["effective_from"]

PACKS: dict[str, Pack] = {p.id: p for p in [
    Pack("core", "Core ICD-10-CM / E/M edits", "All payers", (
        Edit("C01", "Claim has a diagnosis", "deny", "Claim structure", _has_dx),
        Edit("C02", "Code valid for the date of service", "deny",
             f"ICD-10-CM {CODE_SET['release']} (effective {CODE_SET_START})", _valid_for_dos),
        Edit("C03", "Secondary-only code listed first", "deny",
             "ICD-10-CM Official Guidelines (BMI and long-term drug-use codes are secondary)",
             _first_listed, CODE_SET_START),
        Edit("C04", "Excludes1 pair on one claim", "deny", "ICD-10-CM Tabular List Excludes1 notes",
             _excludes1, CODE_SET_START),
        Edit("C05", "Symptom integral to a definitive diagnosis", "review",
             "ICD-10-CM Official Guidelines I.B.5", _integral, CODE_SET_START),
        Edit("C06", "Unspecified code where documentation is specific", "review",
             "ICD-10-CM Official Guidelines (code to the highest specificity documented)",
             _specificity, CODE_SET_START),
        Edit("C07", "Preventive exam with problem-oriented E/M", "review",
             "E/M documentation rules (separately identifiable service)", _preventive_plus_em, CODE_SET_START),
        Edit("C08", "Adult-only code for a minor", "deny", "ICD-10-CM age edits", _adult_only, CODE_SET_START),
        Edit("C09", "High-level E/M support", "review", "E/M MDM documentation (2021+ office E/M rules)",
             _top_em_support, CODE_SET_START),
        Edit("C10", "New vs established patient", "deny", "E/M code descriptors", _visit_type, CODE_SET_START),
    )),
    Pack("demo-payer-a", "Demo Payer A (fictional)", "Illustrative commercial policy, not a real payer", (
        Edit("A01", "BMI payable only with a weight diagnosis", "deny", "Demo Payer A policy 2027-01",
             _a_bmi_with_weight_dx, "2027-01-01"),
    )),
    Pack("demo-payer-b", "Demo Payer B (fictional)", "Illustrative prepayment-review policy, not a real payer", (
        Edit("B01", "High-level E/M prepayment review", "review", "Demo Payer B policy 2026-10",
             _b_prepay_review, CODE_SET_START, "2027-09-30"),
    )),
]}

PAYERS = {"none": ["core"], "medicare": ["core"], "demo-payer-a": ["core", "demo-payer-a"],
          "demo-payer-b": ["core", "demo-payer-b"]}


def _ncci_packs() -> list[Pack]:
    """Medicare's own packs from operator-supplied tables: NCCI quarters and coverage policies (coverage.py)."""
    from . import coverage, ncci
    return ncci.packs() + coverage.packs()


def all_packs() -> dict[str, Pack]:
    out = dict(PACKS)
    for p in _ncci_packs():
        out[p.id] = p
    return out


def payer_pack_ids(payer: str | None) -> list[str]:
    ids = list(PAYERS.get(payer or "none", PAYERS["none"]))
    if (payer or "none") == "medicare":
        ids += [p.id for p in _ncci_packs()]
    return ids


def packs_for(payer: str | None) -> list[Pack]:
    key = payer or "none"
    if key != "medicare":
        return [PACKS[i] for i in PAYERS.get(key, PAYERS["none"])]
    ncci_packs = _ncci_packs()
    table = {**PACKS, **{p.id: p for p in ncci_packs}}
    return [table[i] for i in [*PAYERS["medicare"], *(p.id for p in ncci_packs)] if i in table]


def evaluate(codes: list[str], em: str | None, text: str = "", payer: str | None = None,
             dos: str | dt.date | None = None, procedures: list[str] | None = None,
             units: dict[str, int] | None = None) -> dict:
    """Run every edit in force for the payer on the date of service. Deterministic and replayable."""
    if payer and payer not in PAYERS:
        raise ValueError(f"Unknown payer '{payer}'; use one of {sorted(PAYERS)}")
    ctx = claim_context(codes, em, text, dos, procedures, units)
    findings, skipped, ran = [], [], 0
    packs = packs_for(payer)
    for pack in packs:
        for e in pack.edits:
            if not e.active(ctx.dos):
                skipped.append(e.id)
                continue
            ran += 1
            for msg in e.check(ctx):
                findings.append({"edit": e.id, "pack": pack.id, "title": e.title, "severity": e.severity,
                                 "message": msg, "source": e.source})
    return {
        "payer": payer or "none", "date_of_service": ctx.dos.isoformat(),
        "packs": [{"id": p.id, "name": p.name, "version": p.version} for p in packs],
        "edits_run": ran, "not_in_force": skipped, "findings": findings,
        "clean": not any(f["severity"] == "deny" for f in findings),
    }


def catalog() -> dict:
    return {"payers": {k: payer_pack_ids(k) for k in PAYERS}, "packs": [{
        "id": p.id, "name": p.name, "scope": p.scope, "version": p.version,
        "edits": [{"id": e.id, "title": e.title, "severity": e.severity, "source": e.source,
                   "effective_from": e.effective_from, "effective_to": e.effective_to} for e in p.edits],
    } for p in all_packs().values()]}
