"""CMS National Correct Coding Initiative (NCCI) practitioner edits: PTP pairs and MUE limits.

Files live under data/reference/ncci/<quarter>/ (or $CODINGICT_REFDATA/ncci) and are
produced by scripts/fetch_ncci.py. Nothing here downloads anything, and the raw tables are
git-ignored: they carry AMA CPT codes and are fetched under CMS's CPT licence.

  <quarter>/ptp/*.txt   Column1, Column2, ..., Effective Date, Deletion Date, Modifier, Rationale
  <quarter>/mue/*.csv   HCPCS/CPT Code, Practitioner Services MUE Values, Indicator, Rationale

Each quarter on disk becomes one versioned edit pack (`ncci-2026Q4`, version `2026Q4`) whose
edits are in force only for dates of service inside that quarter:

  N01  PTP pair, modifier indicator 0 (no modifier can bypass)   deny
  N02  PTP pair, modifier indicator 1 (modifier may bypass)      review
  N03  billed units above the MUE limit for the code             deny

PTP pairs match procedure codes on the claim, which are the E/M code plus any
`ClaimCtx.procedures`. MUE compares billed units (`ClaimCtx.units`, default one per code
occurrence) with the table's limit.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import re
import sys
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

from .edits import ClaimCtx, Edit, Pack

ROOT = Path(os.environ.get("CODINGICT_REFDATA", Path(__file__).resolve().parents[2] / "data" / "reference")) / "ncci"
_QUARTER = re.compile(r"^\d{4}Q[1-4]$")
_CODE = re.compile(r"^[A-Za-z0-9]+$")

# (modifier indicator, effective date, deletion date, rationale)
PtpRow = tuple[str, str | None, str | None, str]
# (max units, adjudication indicator, rationale)
MueRow = tuple[int, str, str]


def quarter_bounds(quarter: str) -> tuple[str, str]:
    m = re.fullmatch(r"(\d{4})Q([1-4])", quarter.upper())
    if not m:
        raise ValueError(f"Not a quarter: {quarter!r}")
    y, q = int(m.group(1)), int(m.group(2))
    start = dt.date(y, 3 * (q - 1) + 1, 1)
    next_start = dt.date(y + 1, 1, 1) if q == 4 else dt.date(y, 3 * q + 1, 1)
    return start.isoformat(), (next_start - dt.timedelta(days=1)).isoformat()


def _date8(raw: str) -> str | None:
    raw = raw.strip()
    return f"{raw[:4]}-{raw[4:6]}-{raw[6:8]}" if re.fullmatch(r"\d{8}", raw) else None


def parse_ptp_line(line: str) -> tuple[str, str, str, str | None, str | None, str] | None:
    """One row of a PTP TXT file, or None for header/copyright/malformed rows.

    Indicator 9 (not applicable) and rows with a deletion date are not active edits; the
    deletion date is kept so a row can be matched against the date of service.
    """
    cols = line.rstrip("\r\n").split("\t")
    if len(cols) < 7:
        return None
    c1, c2 = cols[0].strip().upper(), cols[1].strip().upper()
    if not (_CODE.match(c1) and _CODE.match(c2)):
        return None
    mod = cols[5].strip()
    if mod not in ("0", "1"):
        return None
    dele = cols[4].strip()
    deletion = None if dele in ("*", "") else _date8(dele)
    return c1, c2, mod, _date8(cols[3]), deletion, " ".join(cols[6].split())


def load_ptp(paths: list[Path], quarter_start: str | None = None) -> dict[str, dict[str, PtpRow]]:
    """col1 -> {col2: row} for rows that can still be in force during the quarter."""
    table: dict[str, dict[str, PtpRow]] = {}
    for path in paths:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                r = parse_ptp_line(line)
                if not r:
                    continue
                c1, c2, mod, eff, dele, why = r
                if dele and quarter_start and dele < quarter_start:
                    continue
                table.setdefault(sys.intern(c1), {})[sys.intern(c2)] = (mod, eff, dele, sys.intern(why))
    return table


def parse_mue(text: str) -> dict[str, MueRow]:
    """Parse a practitioner MUE CSV, skipping its AMA copyright preamble."""
    out: dict[str, MueRow] = {}
    started = False
    for row in csv.reader(io.StringIO(text, newline="")):
        if not row:
            continue
        first = row[0].strip()
        if not started:
            head = " ".join(first.split())
            if "CPT Code" in head and len(row) >= 3:
                started = True
            continue
        code = first.upper()
        if not _CODE.match(code) or len(row) < 3:
            continue
        try:
            limit = int(str(row[1]).strip())
        except ValueError:
            continue
        if limit <= 0:
            continue
        indicator = " ".join(str(row[2]).split())
        why = " ".join(str(row[3]).split()) if len(row) > 3 else ""
        out[sys.intern(code)] = (limit, indicator, why)
    return out


def load_mue(path: Path) -> dict[str, MueRow]:
    return parse_mue(path.read_text(encoding="utf-8", errors="replace"))


@dataclass(frozen=True)
class Quarter:
    quarter: str
    effective_from: str
    effective_to: str
    ptp: dict[str, dict[str, PtpRow]]
    mue: dict[str, MueRow]


def _files(folder: Path, suffix: str) -> list[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() == suffix)


def _window(qdir: Path, quarter: str) -> tuple[str, str]:
    manifest = qdir / "manifest.json"
    if manifest.exists():
        try:
            m = json.loads(manifest.read_text(encoding="utf-8"))
            if m.get("effective_from") and m.get("effective_to"):
                return str(m["effective_from"]), str(m["effective_to"])
        except (OSError, ValueError):
            pass
    return quarter_bounds(quarter)


@lru_cache(maxsize=8)
def _load(qdir: Path) -> Quarter | None:
    quarter = qdir.name.upper()
    start, end = _window(qdir, quarter)
    ptp_files, mue_files = _files(qdir / "ptp", ".txt"), _files(qdir / "mue", ".csv")
    if not ptp_files and not mue_files:
        return None
    ptp = load_ptp(ptp_files, quarter_start=start) if ptp_files else {}
    mue: dict[str, MueRow] = {}
    for f in mue_files:
        mue.update(load_mue(f))
    return Quarter(quarter, start, end, ptp, mue)


def load_quarter(qdir: Path) -> Quarter | None:
    """Parsed quarter (PTP/MUE tables) for one directory; None when it has no tables."""
    return _load(Path(qdir))


def _codes(c: ClaimCtx) -> list[str]:
    out = [c.em.strip().upper()] if c.em else []
    out += [p.strip().upper() for p in c.procedures if p and p.strip()]
    return [p for p in out if p]


def _ptp_check(ptp: dict[str, dict[str, PtpRow]], quarter: str, indicator: str) -> Callable[[ClaimCtx], list[str]]:
    def check(c: ClaimCtx) -> list[str]:
        present = set(_codes(c))
        if len(present) < 2:
            return []
        dos, out = c.dos.isoformat(), []
        for c1 in sorted(present):
            row = ptp.get(c1)
            if not row:
                continue
            for c2 in sorted(present):
                hit = row.get(c2) if c2 != c1 else None
                if not hit or hit[0] != indicator:
                    continue
                _, eff, dele, why = hit
                if (eff and dos < eff) or (dele and dos > dele):
                    continue
                tail = f" ({why})" if why else ""
                if indicator == "0":
                    out.append(f"NCCI PTP {quarter}: {c2} is not payable with {c1}; the pair's modifier indicator "
                               f"is 0, so no modifier can bypass it{tail}")
                else:
                    out.append(f"NCCI PTP {quarter}: {c2} is bundled with {c1}; payable only when a separately "
                               f"identifiable service is documented and an appropriate modifier is appended{tail}")
        return out
    check.__name__ = f"ptp_indicator_{indicator}"
    return check


def _mue_check(mue: dict[str, MueRow], quarter: str) -> Callable[[ClaimCtx], list[str]]:
    def check(c: ClaimCtx) -> list[str]:
        codes = _codes(c)
        if not codes or not mue:
            return []
        billed: dict[str, int] = {}
        for code in codes:
            billed[code] = billed.get(code, 0) + 1
        for code, units in (c.units or {}).items():
            key = code.strip().upper()
            if key in billed and isinstance(units, int) and units > billed[key]:
                billed[key] = units
        out = []
        for code in sorted(billed):
            hit = mue.get(code)
            if not hit or billed[code] <= hit[0]:
                continue
            limit, indicator, why = hit
            detail = f" — {why}" if why else ""
            out.append(f"MUE {quarter}: {code} billed with {billed[code]} unit(s); the Medicare MUE limit is "
                       f"{limit} ({indicator}){detail}")
        return out
    check.__name__ = "mue_units"
    return check


@lru_cache(maxsize=8)
def _pack(qdir: Path) -> Pack | None:
    q = _load(qdir)
    if q is None:
        return None
    edits: list[Edit] = []
    if q.ptp:
        edits += [
            Edit("N01", "NCCI PTP pair: modifier not allowed (indicator 0)", "deny",
                 f"CMS NCCI PTP practitioner edits {q.quarter}", _ptp_check(q.ptp, q.quarter, "0"),
                 q.effective_from, q.effective_to),
            Edit("N02", "NCCI PTP pair: modifier may bypass (indicator 1)", "review",
                 f"CMS NCCI PTP practitioner edits {q.quarter}", _ptp_check(q.ptp, q.quarter, "1"),
                 q.effective_from, q.effective_to),
        ]
    if q.mue:
        edits.append(Edit("N03", "Medically unlikely edit: units above MUE limit", "deny",
                          f"CMS NCCI MUE practitioner table {q.quarter}", _mue_check(q.mue, q.quarter),
                          q.effective_from, q.effective_to))
    return Pack(f"ncci-{q.quarter}", f"CMS NCCI PTP and MUE edits ({q.quarter})",
                "Medicare NCCI practitioner edits (PTP and MUE)", tuple(edits), version_label=q.quarter)


def quarters(root: Path | None = None) -> list[Path]:
    base = root or ROOT
    if not base.exists():
        return []
    return sorted((d for d in base.iterdir() if d.is_dir() and _QUARTER.match(d.name.upper())),
                  key=lambda p: p.name.upper())


def packs(root: Path | None = None) -> list[Pack]:
    """One edit pack per quarter found on disk; empty when nothing was fetched."""
    return [p for p in (_pack(d) for d in quarters(root)) if p is not None]


def status(root: Path | None = None) -> dict:
    """Quarters on disk (file counts and effective window only; does not parse the tables)."""
    out = []
    for d in quarters(root):
        q = d.name.upper()
        start, end = _window(d, q)
        ptp, mue = _files(d / "ptp", ".txt"), _files(d / "mue", ".csv")
        if ptp or mue:
            out.append({"quarter": q, "effective_from": start, "effective_to": end,
                        "ptp_files": len(ptp), "mue_files": len(mue)})
    return {"quarters": out}


def clear_cache() -> None:
    _load.cache_clear()
    _pack.cache_clear()
