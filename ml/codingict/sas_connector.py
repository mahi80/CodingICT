"""Connector for work done in SAS Base: read the datasets it produced and the rules written in its programs.

We do not run SAS. Two things come across:
  * datasets (.sas7bdat, .xpt transport files) -> the same batch preview as a CSV upload
  * programs (.sas) -> PROC FORMAT lookups, ICD-10 codes the logic mentions, and a list of what was
    not translated (IF/WHEN logic, macros), so a coder can see what still needs a human to port.
"""
from __future__ import annotations

import csv
import io
import re
import tempfile
from pathlib import Path

from . import intake

SAS7B_MAGIC = b"\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\xc2\xea\x81\x60\xb3\x14\x11\xcf\xbd\x92\x08\x00\x09\xc7\x31\x8c\x18\x1f\x10\x11"
XPT_MAGIC = b"HEADER RECORD*******"


def kind(data: bytes, filename: str = "") -> str:
    ext = Path(filename).suffix.lower()
    if data[:32] == SAS7B_MAGIC or ext == ".sas7bdat" and data[:8] == b"\x00" * 8:
        return "sas7bdat"
    if data[:20] == XPT_MAGIC or ext == ".xpt":
        return "xpt"
    if ext == ".sas" or ext == ".log":
        return "program"
    raise intake.IntakeError("Not a SAS dataset (.sas7bdat, .xpt) or program (.sas).")


def dataset_to_csv(data: bytes, filename: str = "") -> bytes:
    """Read a SAS dataset and hand it on as CSV bytes, so every CSV check (note column, short notes, ids) applies."""
    import pyreadstat
    k = kind(data, filename)
    if k not in ("sas7bdat", "xpt"):
        raise intake.IntakeError("That is a SAS program, not a dataset.")
    if len(data) > intake.MAX_BYTES:
        raise intake.IntakeError(f"The file is larger than {intake.MAX_BYTES // (1024 * 1024)} MB.")
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / ("in." + ("sas7bdat" if k == "sas7bdat" else "xpt"))
        p.write_bytes(data)
        try:
            df, _meta = (pyreadstat.read_sas7bdat if k == "sas7bdat" else pyreadstat.read_xport)(str(p), row_limit=intake.MAX_CSV_ROWS + 1)
        except Exception as e:  # pyreadstat raises a bare ReadstatError
            raise intake.IntakeError(f"The SAS file could not be read: {e}") from e
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow([str(c) for c in df.columns])
    for row in df.itertuples(index=False):
        w.writerow(["" if v is None or v != v else str(v) for v in row])
    return out.getvalue().encode("utf-8")


def parse_dataset(data: bytes, filename: str = "", note_column: str | None = None) -> dict:
    out = intake.parse_csv(dataset_to_csv(data, filename), note_column)
    out["source"] = {"system": "SAS", "format": kind(data, filename)}
    return out


# --------------------------------------------------------------------------- programs
_FORMAT = re.compile(r"proc\s+format\b[^;]*;(.*?)\brun\s*;", re.I | re.S)
_VALUE = re.compile(r"\bvalue\s+(\$?\w+)\s*(.*?);", re.I | re.S)
_PAIR = re.compile(r"""(?P<k>'[^']*'|"[^"]*"|[\w.\-,\s]+?)\s*=\s*(?P<v>'[^']*'|"[^"]*")""", re.S)
_ICD = re.compile(r"\b[A-TV-Z][0-9][0-9AB](?:\.[0-9A-Z]{1,4})?\b")
_LIB = re.compile(r"\blibname\s+(\w+)\s+(?:\w+\s+)?['\"]([^'\"]+)['\"]", re.I)
_DATA = re.compile(r"\bdata\s+([\w.]+)\s*;", re.I)
_SET = re.compile(r"\b(?:set|merge)\s+([\w.\s()=]+?);", re.I)
_MACRO = re.compile(r"%macro\s+(\w+)", re.I)
_LOGIC = re.compile(r"\b(?:if\b[^;]*\bthen|select\s*\(|when\s*\()", re.I)


def _strip_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", " ", src, flags=re.S)
    return re.sub(r"(?m)^\s*\*[^;]*;", " ", src)


def parse_program(text: str) -> dict:
    src = _strip_comments(text)
    formats: dict[str, dict[str, str]] = {}
    for block in _FORMAT.findall(src):
        for name, body in _VALUE.findall(block):
            pairs = {}
            for m in _PAIR.finditer(body):
                key = m.group("k").strip().strip("'\"")
                pairs[key] = m.group("v").strip().strip("'\"")
            if pairs:
                formats[name.lstrip("$")] = pairs
    codes = sorted(set(_ICD.findall(src)))
    logic = len(_LOGIC.findall(src))
    macros = sorted(set(_MACRO.findall(src)))
    reads = sorted({t for g in _SET.findall(src) for t in re.findall(r"[\w]+\.[\w]+|\b[\w]+\b", g)
                    if t.lower() not in {"set", "merge", "by", "in", "keep", "drop", "where", "rename"}})[:40]
    findings = []
    if logic:
        findings.append(f"{logic} IF/WHEN rule(s) in the program were not converted. A coder should port them into flow steps.")
    if macros:
        findings.append("Macros are not expanded: " + ", ".join(macros) + ".")
    return {"formats": formats, "format_entries": sum(len(v) for v in formats.values()), "icd10_codes": codes,
            "libraries": [{"name": n, "path": p} for n, p in _LIB.findall(src)], "datasets_written": sorted(set(_DATA.findall(src)))[:40],
            "datasets_read": reads, "logic_rules": logic, "macros": macros, "not_converted": findings}
