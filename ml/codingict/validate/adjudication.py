"""Import two-coder adjudicated labels, keeping disagreement reasons as provenance."""
from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path

from ..synth import Encounter

_SPLIT = re.compile(r"[;,|\s]+")


def _codes(value) -> list[str]:
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return [str(x).strip().upper() for x in value if str(x).strip()]
    return [c.strip().upper() for c in _SPLIT.split(str(value)) if c.strip()]


def _records(path: Path) -> list[dict]:
    raw = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return list(csv.DictReader(io.StringIO(raw)))
    if suffix == ".json":
        data = json.loads(raw)
        return data if isinstance(data, list) else data.get("records", [])
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def load(path: Path) -> list[Encounter]:
    """Read adjudicated records (JSONL/JSON/CSV) into Encounters with adjudication provenance.

    Disagreements must carry an adjudicated code set and a non-empty `disagreement_reason`; otherwise the
    record is rejected rather than silently treated as agreed.
    """
    path = Path(path)
    out: list[Encounter] = []
    for i, r in enumerate(_records(path)):
        text = str(r.get("text") or r.get("note") or "").strip()
        if len(text) < 20:
            raise ValueError(f"record {i}: note text is missing or too short")
        coder1 = _codes(r.get("coder1_codes") or r.get("coder_1"))
        coder2 = _codes(r.get("coder2_codes") or r.get("coder_2"))
        final = _codes(r.get("adjudicated_codes") or r.get("final_codes") or r.get("adjudicated"))
        disagree = bool(coder1 or coder2) and coder1 != coder2
        reason = str(r.get("disagreement_reason") or r.get("reason") or "").strip()
        if disagree and not final:
            raise ValueError(f"record {i}: coders disagree and no adjudicated code set was supplied")
        if disagree and not reason:
            raise ValueError(f"record {i}: coders disagree and disagreement_reason is missing")
        if not final:
            final = coder1 or coder2
        if not final:
            raise ValueError(f"record {i}: no codes supplied")
        em = r.get("adjudicated_em") or r.get("final_em") or r.get("em") or None
        enc = Encounter(
            id=str(r.get("id") or f"adj-{i:06d}"),
            specialty=str(r.get("specialty") or "Unknown").strip(),
            patient_type=str(r.get("patient_type") or ""),
            preventive=em is None,
            text=text,
            concepts=_codes(r.get("concepts")) or final,
            codes=final,
            em=str(em) if em not in (None, "") else None,
            facts={"adjudication": {
                "coder1_codes": coder1, "coder2_codes": coder2, "adjudicated_codes": final,
                "disagreed": disagree, "disagreement_reason": reason or None,
            }},
        )
        for name in ("patient", "patient_id", "site", "time", "service_date", "payer"):
            val = r.get(name)
            if val not in (None, ""):
                setattr(enc, name, str(val))
        out.append(enc)
    return out
