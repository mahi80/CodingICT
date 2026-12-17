"""Load real labeled encounters, so the pipeline trains on your data and not on the synthetic generator.

Accepted formats (one encounter per row):

JSONL / JSON array
    {"text": "...note...", "codes": ["E11.22", "N18.31"], "em": "99214",
     "concepts": ["E11.9", "N18.31"], "specialty": "Primary care", "id": "123"}

CSV
    text,codes,em,specialty,id
    "...note...","E11.22;N18.31",99214,Primary care,123

Only `text` and `codes` are required.
* `codes` are the final billed ICD-10-CM codes (what a certified coder assigned).
* `concepts` (optional) are the documented conditions before guideline rules.
  Without them the neural model learns the final codes directly. Rules still run,
  and they are idempotent on final codes.
* `em` (optional) is the office E/M level. Without it, E/M is left out of claim accuracy.
"""

from __future__ import annotations

import csv
import io
import json
import random
import re
from pathlib import Path

from .synth import Encounter

_SPLIT = re.compile(r"[;,|\s]+")


def _codes(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, list):
        return [str(x).strip().upper() for x in v if str(x).strip()]
    return [c.strip().upper() for c in _SPLIT.split(str(v)) if c.strip()]


def parse_records(raw: str, fmt: str) -> list[dict]:
    fmt = fmt.lower().lstrip(".")
    if fmt == "csv":
        return list(csv.DictReader(io.StringIO(raw)))
    if fmt == "json":
        data = json.loads(raw)
        return data if isinstance(data, list) else data.get("records", [])
    return [json.loads(l) for l in raw.splitlines() if l.strip()]


def to_encounters(records: list[dict]) -> tuple[list[Encounter], dict]:
    encs, skipped = [], 0
    for i, r in enumerate(records):
        text = (r.get("text") or r.get("note") or "").strip()
        codes = _codes(r.get("codes") or r.get("icd10"))
        if len(text) < 20 or not codes:
            skipped += 1
            continue
        concepts = _codes(r.get("concepts")) or codes
        em = (str(r.get("em")).strip() or None) if r.get("em") not in (None, "") else None
        spec = r.get("specialty") or (re.search(r"^SPECIALTY:\s*(.+)$", text, re.M) or [None, "Unknown"])[1]
        encs.append(Encounter(id=str(r.get("id") or f"rec-{i:06d}"), specialty=str(spec).strip(),
                              patient_type="", preventive=em is None, text=text, concepts=concepts,
                              codes=codes, em=em))
    summary = {
        "records": len(records), "usable": len(encs), "skipped": skipped,
        "with_em": sum(e.em is not None for e in encs),
        "with_concepts": sum(e.concepts != e.codes for e in encs),
        "distinct_codes": len({c for e in encs for c in e.codes}),
        "specialties": sorted({e.specialty for e in encs}),
    }
    return encs, summary


def load_dataset(path: Path, seed: int = 7) -> tuple[list[Encounter], dict]:
    path = Path(path)
    encs, summary = to_encounters(parse_records(path.read_text(), path.suffix))
    random.Random(seed).shuffle(encs)
    return encs, summary


def load_feedback(path: Path) -> list[Encounter]:
    """Coder-reviewed claims written by the flow's finalize step, as training encounters.

    Only governed feedback is used: approvals, and corrections whose reason says the system was wrong."""
    encs = []
    for line in Path(path).read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if not r.get("trainable", True):  # coder said the change was preference, payer policy or missing documentation
            continue
        if r.get("text") and r.get("final_codes"):
            encs.append(Encounter(id=f"fb-{r.get('encounter_id')}", specialty=r.get("specialty") or "Unknown",
                                  patient_type="", preventive=r.get("final_em") is None, text=r["text"],
                                  concepts=r["final_codes"], codes=r["final_codes"], em=r.get("final_em")))
    return encs


def load_unlabeled(path: Path) -> list[str]:
    """Unlabeled notes for JEPA pretraining: .txt (notes separated by blank lines) or JSONL/CSV with 'text'."""
    path = Path(path)
    raw = path.read_text()
    if path.suffix == ".txt":
        return [b.strip() for b in re.split(r"\n\s*\n", raw) if len(b.strip()) >= 20]
    return [str(r.get("text") or r.get("note") or "") for r in parse_records(raw, path.suffix)
            if len(str(r.get("text") or r.get("note") or "")) >= 20]
