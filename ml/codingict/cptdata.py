"""CPT is licensed by the AMA, so the code list cannot ship with this repo.

Put your own licensed extract at data/reference/cpt/cpt.tsv (columns: code, description). It is gitignored.
E/M office-visit codes are accepted without the file because the product already carries them.
"""
from __future__ import annotations

import csv
from functools import lru_cache

from . import refdata
from .codes import EM_LEVELS


@lru_cache(maxsize=1)
def table() -> dict[str, str]:
    p = refdata.ROOT / "cpt" / "cpt.tsv"
    if not p.exists():
        return {}
    with open(p, encoding="utf-8", newline="") as f:
        r = csv.reader(f, delimiter="\t")
        return {row[0].strip(): (row[1].strip() if len(row) > 1 else "") for row in r if row and row[0].strip().isalnum()}


def is_valid(code: str) -> bool | None:
    """True/False when a licensed file or the built-in E/M set can decide, else None."""
    if code in EM_LEVELS:
        return True
    t = table()
    return (code in t) if t else None


def status() -> dict:
    t = table()
    return {"licensed_file_loaded": bool(t), "codes": len(t), "builtin_em": len(EM_LEVELS)}
