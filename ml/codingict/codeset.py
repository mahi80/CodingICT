"""Which ICD-10-CM edition applies on a date of service, and whether a code is valid in it.

ICD-10-CM editions follow the US federal fiscal year: FY2027 covers 2026-10-01 to 2027-09-30. (CMS also publishes an optional
1 April update; it is not modelled here.) A code is judged against the edition in force on the date of service, not the newest
edition. Editions are read from data/reference/icd10cm/<year>/ and only those that were fetched can answer; for any other date
the answer is "unknown", never a guess from a different edition.
"""
from __future__ import annotations

import datetime as dt
from functools import lru_cache

from . import refdata


def edition_for(dos: str | dt.date) -> int:
    d = dt.date.fromisoformat(dos[:10]) if isinstance(dos, str) else dos
    return d.year + 1 if d.month >= 10 else d.year


def edition_window(year: int) -> tuple[str, str]:
    return f"{year - 1}-10-01", f"{year}-09-30"


@lru_cache(maxsize=8)
def _load(year: int) -> dict[str, dict]:
    base = refdata.ROOT / "icd10cm" / str(year)
    files = (sorted(base.glob("*order*.txt")) or sorted(base.glob("*.txt"))) if base.exists() else []
    return refdata.load_icd10cm(files[0]) if files else {}


def available() -> list[int]:
    base = refdata.ROOT / "icd10cm"
    return sorted(int(d.name) for d in base.glob("*") if d.is_dir() and d.name.isdigit() and _load(int(d.name))) if base.exists() else []


def check(code: str, dos: str | dt.date) -> dict:
    """valid is True/False when that edition is loaded, None when it is not."""
    year = edition_for(dos)
    codes = _load(year)
    start, end = edition_window(year)
    out = {"code": code, "date_of_service": str(dos)[:10], "edition": f"FY{year}", "window": [start, end],
           "loaded": bool(codes), "available_editions": [f"FY{y}" for y in available()]}
    if not codes:
        return {**out, "valid": None, "billable": None,
                "note": f"The FY{year} code set is not loaded, so this code cannot be checked for that date. "
                        f"Fetch it with scripts/fetch_reference_data.py icd10cm --year {year}."}
    row = codes.get(code)
    if row is None:
        return {**out, "valid": False, "billable": False, "note": f"{code} is not in the FY{year} code set."}
    note = "" if row["billable"] else f"{code} is a header, not billable in FY{year}; report a more specific code."
    return {**out, "valid": row["billable"], "billable": row["billable"], "title": row["title"], "note": note}
