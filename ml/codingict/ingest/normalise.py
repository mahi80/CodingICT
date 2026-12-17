"""Canonical records with provenance: every field says which page and character range it came from."""
from __future__ import annotations

import re

from ..bill import parse_bill


def _page_of(blocks: list[dict], pos: int) -> int | None:
    for b in blocks:
        if b["start"] <= pos < b["end"] or (pos == b["end"] and b is blocks[-1]):
            return b["page"]
    return None


def _locate(text: str, needle: str, blocks: list[dict], start: int = 0) -> dict | None:
    if not needle:
        return None
    i = text.find(needle, start)
    if i < 0:
        return None
    return {"page": _page_of(blocks, i), "start": i, "end": i + len(needle)}


def normalise(label: str, text: str, blocks: list[dict], source_sha256: str) -> dict:
    out = {"type": label, "source_sha256": source_sha256}
    if label == "invoice":
        bill = parse_bill(text)
        lines, cursor = [], 0
        for it in bill.get("items", []):
            name = it.get("description") or it.get("name") or ""
            where = _locate(text, name, blocks, cursor)
            if where:
                cursor = where["end"]
            lines.append({**it, "source": where})
        out["bill"] = {**{k: v for k, v in bill.items() if k != "items"}, "items": lines}
        out["checks"] = {"lines": len(lines), "lines_without_source": sum(1 for l in lines if not l["source"])}
    elif label in ("clinical_note", "discharge_summary"):
        m = re.search(r"specialty:\s*([^\n]+)", text, re.I)
        out["encounter"] = {"text": text, "specialty": m.group(1).strip() if m else None,
                            "specialty_source": _locate(text, m.group(0), blocks) if m else None}
    else:
        out["text"] = text
    return out
