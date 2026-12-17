"""India rule pack: WHO ICD-10 validation plus PM-JAY / CGHS package-rate tables.

Everything here is deterministic and reads its data from files. The bundled WHO code list is a small starter
subset and the bundled package tables are clearly labelled DEMO/illustrative rows: they are not official WHO,
NHA PM-JAY or CGHS schedules. Point CODINGICT_WHO_ICD10 and CODINGICT_INDIA_RATES at official local files
(see data/README.md) before relying on any rate or coverage decision. The payer or TPA keeps the decision.
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
from functools import lru_cache
from pathlib import Path

from ..refdata import ROOT as REFDATA_ROOT
from . import who_icd10

MARKET = "IN"
CODE_SYSTEM = "WHO ICD-10"
CURRENCY = "INR"
PACK_ID = "india"
PACK_VERSION = "india-rule-pack-1"
PROGRAMS = ("cghs", "pmjay")
DATA_DIR = Path(__file__).resolve().parent / "data"
DEFAULT_RATES_DIR = REFDATA_ROOT / "india"
DISCLAIMER = ("Estimate from the India rule pack and loaded tables. Not a claim decision: official WHO ICD-10 "
              "release, PM-JAY/CGHS schedules, state schemes and the insurer/TPA's delegated authority govern.")

_PROGRAM_ALIASES = {
    "pmjay": ("pmjay", "pm-jay", "pm_jay", "ab-pmjay", "ab_pmjay", "ayushman bharat", "ayushman bharat pm-jay",
              "ayushman bharat pmjay", "hbp"),
    "cghs": ("cghs", "central government health scheme"),
}
_RATE_KEYS = ("rate_inr", "rate", "tariff", "amount", "package_rate", "package_amount")
_CODE_KEYS = ("package_code", "procedure_code", "code", "hbp_code", "package")
_NAME_KEYS = ("package_name", "procedure_name", "name", "description", "title")
_CATEGORY_KEYS = ("category", "specialty", "group")


def normalize_program(program: str) -> str:
    key = re.sub(r"[\s_]+", " ", str(program or "").strip().lower())
    for canon, aliases in _PROGRAM_ALIASES.items():
        if key == canon or key in aliases or key.replace(" ", "-") in aliases:
            return canon
    raise ValueError(f"Unknown India program '{program}'; use one of {list(PROGRAMS)}")


def _truthy(value, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "y")


def _pick(row: dict, keys: tuple[str, ...]) -> str:
    lowered = {str(k).strip().lower().replace(" ", "_"): v for k, v in row.items()}
    for key in keys:
        if key in lowered and lowered[key] not in (None, ""):
            return str(lowered[key]).strip()
    return ""


def _starter_path(program: str) -> Path:
    pick = {"pmjay": "india_pmjay_packages.csv", "cghs": "india_cghs_packages.csv"}[program]
    return DATA_DIR / pick


def _rate_file_in_dir(directory: Path, program: str) -> Path | None:
    if not directory.is_dir():
        return None
    for name in (f"{program}_packages.csv", f"{program}_packages.tsv", f"{program}_packages.json",
                 f"{program}.csv", f"{program}.json"):
        p = directory / name
        if p.is_file():
            return p
    # one generic schedule file per program directory
    hits = sorted(p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in (".csv", ".tsv", ".json")
                  and program in p.name.lower())
    return hits[0] if hits else None


def table_source(program: str, path: str | os.PathLike | None = None) -> Path:
    """Resolve the package-rate table: explicit path, CODINGICT_INDIA_RATES, data/reference/india/, starter."""
    prog = normalize_program(program)
    if path is not None:
        p = Path(path)
        if p.is_dir():
            hit = _rate_file_in_dir(p, prog)
            if hit is None:
                raise FileNotFoundError(f"no {prog} package table found in {p}")
            return hit
        if not p.is_file():
            raise FileNotFoundError(f"package table not found: {p}")
        return p
    env = os.environ.get("CODINGICT_INDIA_RATES")
    if env:
        ep = Path(env)
        if ep.is_dir():
            hit = _rate_file_in_dir(ep, prog)
            if hit is not None:
                return hit
        elif ep.is_file():
            name = ep.name.lower()
            if prog in name or not any(other in name for other in PROGRAMS):
                return ep
        else:
            raise FileNotFoundError(f"CODINGICT_INDIA_RATES path not found: {ep}")
    hit = _rate_file_in_dir(DEFAULT_RATES_DIR, prog)
    return hit or _starter_path(prog)


def _normalize_rows(rows: list[dict], program: str) -> list[dict]:
    out: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = _pick(row, _CODE_KEYS)
        name = _pick(row, _NAME_KEYS)
        if not code and not name:
            continue
        raw_rate = row.get("rate_inr", row.get("rate", row.get("tariff", row.get("amount",
                                                                                   row.get("package_rate")))))
        try:
            rate = float(str(raw_rate).replace(",", "").strip())
        except (TypeError, ValueError):
            continue
        if not math.isfinite(rate) or rate < 0:
            continue
        out.append({
            "program": program, "package_code": code.upper(), "package_name": name or code,
            "category": _pick(row, _CATEGORY_KEYS), "rate_inr": round(rate, 2), "currency": CURRENCY,
            "version": _pick(row, ("version", "schedule_version")) or "unspecified",
            "source": _pick(row, ("source", "schedule")) or "unspecified",
            "official": _truthy(row.get("official")),
        })
    return out


def _read_table(path: Path, program: str) -> list[dict]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("packages", data.get("items", data.get("rows", [])))
        rows = json.loads(json.dumps(list(data or [])))
    else:
        delim = "\t" if suffix in (".tsv", ".tab") else ","
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh, delimiter=delim))
    out = _normalize_rows(rows, program)
    if not out:
        raise ValueError(f"no valid package rows found in {path}")
    return out


@lru_cache(maxsize=8)
def _load_cached(program: str, path_str: str, mtime: float, size: int) -> tuple[dict, ...]:
    return tuple(_read_table(Path(path_str), program))


def load_packages(program: str, path: str | os.PathLike | None = None) -> list[dict]:
    """Return the package rows for 'pmjay' or 'cghs' from the resolved local table."""
    prog = normalize_program(program)
    p = table_source(prog, path)
    st = p.stat()
    return [dict(r) for r in _load_cached(prog, str(p), st.st_mtime, st.st_size)]


def packages(program: str, path: str | os.PathLike | None = None) -> list[dict]:
    return load_packages(program, path)


def clear_cache() -> None:
    _load_cached.cache_clear()


def find_package(program: str, query: str, path: str | os.PathLike | None = None, limit: int = 20) -> list[dict]:
    """Search package code and name (case-insensitive); exact code matches come first."""
    q = str(query or "").strip().lower()
    if not q:
        return []
    rows = load_packages(program, path)
    exact = [r for r in rows if r["package_code"].lower() == q or r["package_name"].lower() == q]
    part = [r for r in rows if r not in exact and (q in r["package_code"].lower() or q in r["package_name"].lower())]
    return (exact + part)[:limit]


def package_rate(program: str, code_or_name: str, path: str | os.PathLike | None = None) -> dict | None:
    """Exact package-code or package-name lookup; returns the row or None."""
    hits = find_package(program, code_or_name, path=path, limit=2)
    return hits[0] if hits else None


def status() -> dict:
    out = {"market": MARKET, "rule_pack": {"id": PACK_ID, "version": PACK_VERSION}, "currency": CURRENCY,
           "code_system": who_icd10.status(), "programs": {}}
    for prog in PROGRAMS:
        p = table_source(prog)
        rows = load_packages(prog)
        official = all(r["official"] for r in rows)
        out["programs"][prog] = {
            "source": str(p), "source_kind": "official_file" if p.resolve() != _starter_path(prog).resolve()
            else "illustrative_starter", "packages": len(rows), "official": official,
            "versions": sorted({r["version"] for r in rows}),
            "note": "Loaded package table is marked official by its supplier." if official else
            "Bundled illustrative DEMO rows only; replace with the official PM-JAY/CGHS schedule.",
        }
    return out


def metadata() -> dict:
    try:
        from ..tpa.clocks import LIMITS
        limits = dict(LIMITS)
        limits_source = "IRDAI master circular on health insurance (29 May 2024)"
    except Exception:  # pragma: no cover - tpa module is optional for the rule pack
        limits, limits_source = {}, ""
    return {
        "market": MARKET, "label": "India", "currency": CURRENCY,
        "code_system": CODE_SYSTEM, "code_set_id": "who-icd10",
        "procedure_codes": "PM-JAY / CGHS package codes",
        "rule_pack": {"id": PACK_ID, "version": PACK_VERSION},
        "claim_format": "NHCX FHIR / PM-JAY / CGHS claim",
        "time_limits": limits, "time_limits_source": limits_source,
        "programs": list(PROGRAMS),
        "disclaimer": DISCLAIMER,
    }


def _finding(rule: str, title: str, severity: str, message: str, source: str) -> dict:
    return {"edit": rule, "rule": rule, "pack": PACK_ID, "title": title, "severity": severity,
            "message": message, "source": source}


def validate_codes(codes: list[str] | str | None, dos=None) -> list[dict]:
    """Validate WHO ICD-10 codes only; returns one check row per unique code."""
    return evaluate(codes, dos=dos)["codes"]


def evaluate(codes: list[str] | str | None, em: str | None = None, text: str = "", procedures: list | None = None,
             program: str | None = None, billed_amount: float | None = None, dos=None,
             units: dict[str, float] | None = None) -> dict:
    """Deterministic India checks: WHO ICD-10 validity, package lookup and package-rate billing comparison."""
    raw_codes = [codes] if isinstance(codes, str) else list(codes or [])
    seen: list[str] = []
    for c in raw_codes:
        norm = who_icd10.normalize_code(str(c))
        if norm and norm not in seen:
            seen.append(norm)
    who_status = who_icd10.status()
    subset = bool(who_status["subset"])
    who_source = f"who_icd10:{who_status['source_kind']}"
    findings: list[dict] = []
    code_checks: list[dict] = []

    if not seen:
        findings.append(_finding("IN01", "Diagnosis code present", "deny",
                                 "No WHO ICD-10 diagnosis code supplied.", who_source))
    for code in seen:
        well_formed = who_icd10.is_well_formed(code)
        rec = who_icd10.lookup(code) if well_formed else None
        if not well_formed:
            findings.append(_finding("IN01", "WHO ICD-10 code format", "deny",
                                     f"'{code}' is not a valid WHO ICD-10 code format (letter + two digits, "
                                     "optional dot suffix).", who_source))
            code_checks.append({"code": code, "valid": False, "reason": "malformed"})
        elif rec is None:
            severity = "review" if subset else "deny"
            note = ("not in the bundled WHO ICD-10 starter subset; confirm against the official WHO release"
                    if subset else "not in the loaded WHO ICD-10 code set")
            findings.append(_finding("IN02", "WHO ICD-10 code membership", severity,
                                     f"'{code}' is {note}.", who_source))
            code_checks.append({"code": code, "valid": False, "reason": "not_found", "subset": subset})
        elif not rec.get("billable", True):
            findings.append(_finding("IN03", "Billable WHO ICD-10 code", "deny",
                                     f"'{code}' is a non-billable category code; code a billable subcategory.",
                                     who_source))
            code_checks.append({"code": code, "valid": False, "reason": "non_billable", "title": rec["title"]})
        else:
            code_checks.append({"code": code, "valid": True, "title": rec["title"]})

    prog = normalize_program(program) if program else None
    proc_list = procedures if isinstance(procedures, list) else ([procedures] if procedures else [])
    found_packages: list[dict] = []
    package_estimate = None
    if proc_list and not prog:
        findings.append(_finding("IN04", "India program selected", "review",
                                 "Procedure/package codes were supplied without an India program "
                                 "(pmjay or cghs), so package rates were not checked.",
                                 "codingict.policies.india"))
    elif proc_list:
        src = table_source(prog)
        rows = load_packages(prog)
        by_code = {r["package_code"].upper(): r for r in rows}
        for item in proc_list:
            if isinstance(item, dict):
                code = str(item.get("package_code") or item.get("code") or "").strip().upper()
            else:
                code = str(item or "").strip().upper()
            row = by_code.get(code)
            if row is None:
                findings.append(_finding("IN04", f"{prog.upper()} package lookup", "review",
                                         f"Package code '{code or '(empty)'}' not found in the {prog.upper()} "
                                         f"table ({src.name}); verify the schedule.", str(src)))
                continue
            rec = dict(row)
            qty = 1.0
            if isinstance(item, dict) and item.get("units") is not None:
                try:
                    qty = float(item["units"])
                except (TypeError, ValueError):
                    qty = 1.0
            for key, value in (units or {}).items():
                if str(key).strip().upper() == code:
                    try:
                        qty = float(value)
                    except (TypeError, ValueError):
                        qty = 1.0
                    break
            if not math.isfinite(qty) or qty < 0:
                qty = 1.0
            rec["units"] = qty
            rec["line_rate"] = round(rec["rate_inr"] * qty, 2)
            found_packages.append(rec)
        if billed_amount is not None:
            try:
                billed = float(billed_amount)
            except (TypeError, ValueError) as exc:
                raise ValueError("billed_amount must be a number") from exc
            if not math.isfinite(billed) or billed < 0:
                raise ValueError("billed_amount must be finite and non-negative")
            total = round(sum(r["line_rate"] for r in found_packages), 2) if found_packages else None
            within = None if total is None else billed <= total + 0.005
            official = bool(found_packages) and all(r["official"] for r in found_packages)
            package_estimate = {"program": prog, "billed_amount": round(billed, 2), "package_total": total,
                                "within_package_rate": within, "official": official,
                                "rates_are_illustrative": not official, "currency": CURRENCY,
                                "estimate": True, "source": str(src)}
            if total is not None and within is False:
                label = "official" if official else "illustrative (not official)"
                findings.append(_finding("IN05", f"{prog.upper()} package-rate comparison", "review",
                                         f"Billed {billed:,.2f} exceeds the {label} {prog.upper()} package total "
                                         f"{total:,.2f} for {len(found_packages)} package line(s).", str(src)))

    return {
        "market": MARKET, "code_system": CODE_SYSTEM, "rule_pack": {"id": PACK_ID, "version": PACK_VERSION},
        "program": prog, "date_of_service": str(dos)[:10] if dos is not None else None,
        "codes": code_checks, "packages": found_packages, "package_estimate": package_estimate,
        "findings": findings, "clean": not any(f["severity"] == "deny" for f in findings),
        "who_icd10": {"source": who_status["source"], "source_kind": who_status["source_kind"],
                      "subset": subset},
        "disclaimer": DISCLAIMER,
    }
