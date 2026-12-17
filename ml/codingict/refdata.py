"""Reference code sets loaded from files, not typed in.

Files live under data/reference (or $CODINGICT_REFDATA). They are produced by
scripts/fetch_reference_data.py. Nothing here downloads anything.

  icd10cm/<year>/*order*.txt   CMS fixed-width order file (public domain; safe to commit)
  rxnorm/rxnorm_names.tsv      drug names from RxNav (gitignored)
  snomed/snomed_to_icd10.tsv   derived map from your own licensed SNOMED CT files (gitignored)
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

ROOT = Path(os.environ.get("CODINGICT_REFDATA", Path(__file__).resolve().parents[2] / "data" / "reference"))


def parse_order_line(line: str) -> dict | None:
    """One line of the CMS order file: order(5) code(7) billable(1) short(60) long(rest)."""
    if len(line) < 17 or not line[:5].strip().isdigit():
        return None
    code = line[6:13].strip()
    if not code:
        return None
    return {"code": f"{code[:3]}.{code[3:]}" if len(code) > 3 else code,
            "billable": line[14:15] == "1", "short": line[16:76].strip(), "title": line[77:].strip() or line[16:76].strip()}


def load_icd10cm(path: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        r = parse_order_line(raw)
        if r:
            out[r["code"]] = r
    return out


@lru_cache(maxsize=1)
def icd10cm() -> tuple[str, dict[str, dict]]:
    """(year, codes) for the newest year found, or ("", {}) when nothing was fetched yet."""
    base = ROOT / "icd10cm"
    years = sorted((d for d in base.glob("*") if d.is_dir()), reverse=True) if base.exists() else []
    for y in years:
        files = sorted(y.glob("*order*.txt")) or sorted(y.glob("*.txt"))
        if files:
            return y.name, load_icd10cm(files[0])
    return "", {}


def search(q: str, limit: int = 20) -> list[dict]:
    q = q.strip().lower()
    _, codes = icd10cm()
    if not q or not codes:
        return []
    exact = [v for k, v in codes.items() if k.lower() == q]
    pre = [v for k, v in codes.items() if k.lower().startswith(q) and v not in exact]
    words = q.split()
    txt = [v for v in codes.values() if all(w in v["title"].lower() for w in words) and v not in exact and v not in pre]
    return (exact + pre + txt)[:limit]


def status() -> dict:
    from .ncci import status as ncci_status
    y, c = icd10cm()
    return {"icd10cm": {"year": y or None, "codes": len(c), "billable": sum(1 for v in c.values() if v["billable"])},
            "rxnorm": (ROOT / "rxnorm" / "rxnorm_names.tsv").exists(),
            "snomed_map": (ROOT / "snomed" / "snomed_to_icd10.tsv").exists(),
            "ncci": ncci_status(ROOT / "ncci")["quarters"],
            "in_use_by_model": "303-code outpatient catalog (codes.py)"}


def is_valid(code: str) -> bool | None:
    """True/False when the full ICD-10-CM set is loaded, None when it is not."""
    _, c = icd10cm()
    return (code in c and c[code]["billable"]) if c else None
