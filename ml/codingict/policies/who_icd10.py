"""WHO ICD-10 code set loader, validation and search for the India market.

The bundled file `data/who_icd10_starter.csv` is a small, hand-curated STARTER subset for local checks and
tests. It is not the complete official WHO ICD-10 release. To use the full code set, put your licensed or
national copy (CSV, TSV or JSON with code/title columns) under data/reference/who_icd10/ or point
CODINGICT_WHO_ICD10 at the file or directory. That folder is git-ignored so third-party files stay local.

Supported rows: CSV/TSV with a header containing code and title/description/name (optional chapter, billable),
or JSON as a list of objects, {"codes": [...]} or {"codes": {"I10": "title", ...}}.
"""
from __future__ import annotations

import csv
import json
import os
import re
from functools import lru_cache
from pathlib import Path

from ..refdata import ROOT as REFDATA_ROOT

STARTER = Path(__file__).resolve().parent / "data" / "who_icd10_starter.csv"
DEFAULT_DIR = REFDATA_ROOT / "who_icd10"
_CODE = re.compile(r"^[A-Z][0-9]{2}(?:\.[0-9A-Z]{1,4})?$")
_CODE_KEYS = ("code", "icd10", "icd10code", "icd", "diagnosis_code")
_TITLE_KEYS = ("title", "description", "name", "short", "long_title", "short_title")
_CHAPTER_KEYS = ("chapter", "chapter_no", "chapter_number")


def normalize_code(code: str) -> str:
    """Uppercase and restore the dot in a WHO ICD-10 code (E119 -> E11.9); codeless input is left as-is."""
    raw = re.sub(r"\s+", "", str(code or "")).upper()
    if len(raw) > 3 and "." not in raw:
        raw = f"{raw[:3]}.{raw[3:]}"
    return raw


def is_well_formed(code: str) -> bool:
    return bool(_CODE.match(normalize_code(code)))


def _truthy(value, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "y", "billable")


def _pick(row: dict, keys: tuple[str, ...]) -> str:
    lowered = {str(k).strip().lower().replace(" ", "_"): v for k, v in row.items()}
    for key in keys:
        if key in lowered and lowered[key] not in (None, ""):
            return str(lowered[key]).strip()
    return ""


def _row(code: str, title: str, chapter: str = "", billable=True) -> dict:
    norm = normalize_code(code)
    return {"code": norm, "title": title.strip() or norm, "chapter": chapter.strip() or "",
            "billable": _truthy(billable)}


def _from_rows(rows: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = _pick(row, _CODE_KEYS)
        if not code or not is_well_formed(code):
            continue
        title = _pick(row, _TITLE_KEYS)
        chapter = _pick(row, _CHAPTER_KEYS)
        billable = row.get("billable", row.get("Billable", True))
        rec = _row(code, title, chapter, billable)
        out[rec["code"]] = rec
    return out


def _read_file(path: Path) -> dict[str, dict]:
    suffix = path.suffix.lower()
    if suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data = data.get("codes", data.get("icd10", data))
            if isinstance(data, dict):
                rows = []
                for k, v in data.items():
                    if isinstance(v, str):
                        rows.append({"code": k, "title": v})
                    elif isinstance(v, dict):
                        rows.append({"code": k, **v})
            else:
                rows = list(data or [])
        else:
            rows = list(data or [])
        return _from_rows(rows)
    delim = "\t" if suffix in (".tsv", ".tab") else ","
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        return _from_rows(list(csv.DictReader(fh, delimiter=delim)))


def _find_in_dir(directory: Path) -> Path | None:
    if not directory.is_dir():
        return None
    preferred = [directory / "who_icd10.csv", directory / "who_icd10.tsv", directory / "who_icd10.json",
                 directory / "icd10.csv", directory / "icd10.tsv", directory / "icd10.json"]
    found = [p for p in preferred if p.is_file()]
    if not found:
        found = sorted(p for p in directory.iterdir()
                       if p.is_file() and p.suffix.lower() in (".csv", ".tsv", ".tab", ".json", ".txt"))
    return found[0] if found else None


def source_path(path: str | os.PathLike | None = None) -> Path:
    """Resolve the file to load: explicit path, CODINGICT_WHO_ICD10, data/reference/who_icd10/, then starter."""
    if path is not None:
        p = Path(path)
        if p.is_dir():
            hit = _find_in_dir(p)
            if hit is None:
                raise FileNotFoundError(f"no WHO ICD-10 file found in {p}")
            return hit
        if not p.is_file():
            raise FileNotFoundError(f"WHO ICD-10 file not found: {p}")
        return p
    env = os.environ.get("CODINGICT_WHO_ICD10")
    if env:
        return source_path(env)
    hit = _find_in_dir(DEFAULT_DIR)
    return hit or STARTER


@lru_cache(maxsize=8)
def _load_cached(path_str: str, mtime: float, size: int) -> dict[str, dict]:
    codes = _read_file(Path(path_str))
    if not codes:
        raise ValueError(f"no valid WHO ICD-10 codes found in {path_str}")
    return codes


def load_who_icd10(path: str | os.PathLike | None = None) -> dict[str, dict]:
    """Return {code: {code, title, chapter, billable}} for the resolved WHO ICD-10 file."""
    p = source_path(path)
    st = p.stat()
    return {k: dict(v) for k, v in _load_cached(str(p), st.st_mtime, st.st_size).items()}


def codes() -> dict[str, dict]:
    return load_who_icd10()


def clear_cache() -> None:
    _load_cached.cache_clear()


def lookup(code: str) -> dict | None:
    return codes().get(normalize_code(code))


def is_valid(code: str) -> bool:
    return normalize_code(code) in codes()


def validate_code(code: str) -> dict:
    """Check format and membership; membership failures are flagged as subset-dependent."""
    norm = normalize_code(code)
    if not norm:
        return {"code": norm, "valid": False, "reason": "empty code"}
    if not is_well_formed(norm):
        return {"code": norm, "valid": False, "reason": "not a WHO ICD-10 code format (letter + 2 digits, optional dot suffix)"}
    rec = lookup(norm)
    if rec:
        return {"code": norm, "valid": bool(rec.get("billable", True)), "reason": "" if rec.get("billable", True)
                else "category code is not billable", "title": rec["title"], "source": status()["source_kind"]}
    subset = status()["subset"]
    return {"code": norm, "valid": False, "in_loaded_set": False, "subset": subset,
            "reason": "not in bundled starter subset (load the official WHO ICD-10 file for full coverage)"
            if subset else "not in WHO ICD-10 code set", "source": status()["source_kind"]}


def search(q: str, limit: int = 20) -> list[dict]:
    q = normalize_code(q) if is_well_formed(q) else str(q or "").strip().lower()
    if not q:
        return []
    allc = codes()
    exact = [allc[k] for k in allc if k.lower() == q.lower()]
    pre = [v for k, v in allc.items() if k.lower().startswith(q.lower()) and v not in exact]
    words = q.lower().split()
    txt = [v for v in allc.values() if all(w in (v["title"] + " " + v["code"]).lower() for w in words)
           and v not in exact and v not in pre]
    return (exact + pre + txt)[:limit]


def status(path: str | os.PathLike | None = None) -> dict:
    p = source_path(path)
    allc = load_who_icd10(str(p))
    starter = p.resolve() == STARTER.resolve()
    return {
        "code_set": "WHO ICD-10",
        "market": "IN",
        "source": str(p),
        "source_kind": "starter" if starter else "official_file",
        "subset": starter,
        "codes": len(allc),
        "billable": sum(1 for v in allc.values() if v["billable"]),
        "note": ("Bundled starter subset only; not the complete official WHO ICD-10 release. "
                 "Load your licensed/national file for full coverage.") if starter else
                "Loaded from a user-supplied WHO ICD-10 file; verify its release and licence locally.",
    }
