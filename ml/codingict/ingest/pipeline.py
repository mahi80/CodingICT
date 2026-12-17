"""secure -> layout -> classify -> normalise, and the route."""
from __future__ import annotations

from pathlib import Path

from .classify import classify
from .layout import LayoutEngine, default_engine
from .normalise import normalise
from .secure import check, store_original


def process(data: bytes, filename: str, store_root: Path | None = None, engine: LayoutEngine | None = None,
            expect: str | None = None) -> dict:
    """Raises secure.Rejected for an unsafe file (nothing stored). Otherwise returns the record and its route."""
    meta = check(data, filename)
    stored = str(store_original(store_root, data, meta["sha256"])) if store_root else None
    lay = (engine or default_engine()).analyse(data, filename)
    cls = classify(lay["text"])
    rec = normalise(cls["label"], lay["text"], lay["blocks"], meta["sha256"])
    reasons = []
    if not cls["confident"]:
        reasons.append(f"document type unclear ({cls['label']} vs {cls['runner_up']}, margin {cls['margin']:.1f})")
    if expect and cls["label"] != expect:
        reasons.append(f"expected a {expect}, this reads as {cls['label']}")
    q = lay.get("quality") or {}
    if q.get("status") not in (None, "good", "ok", "green"):
        reasons.append(f"reading quality is {q.get('status')}")
    confs = [b["confidence"] for b in lay["blocks"] if b.get("confidence") is not None]
    if confs and min(confs) < 0.80:
        reasons.append(f"OCR confidence {min(confs):.0%} on at least one page")
    if meta["malware_scan"] == "not_scanned":
        reasons.append("no malware scanner configured")
    if rec.get("checks", {}).get("lines_without_source"):
        reasons.append(f"{rec['checks']['lines_without_source']} bill line(s) could not be traced to the page")
    blocking = [r for r in reasons if not r.startswith("no malware scanner")]
    return {"file": meta, "stored": stored, "layout": {"engine": lay["engine"], "limits": lay["limits"], "quality": q},
            "class": cls, "record": rec, "route": "human_review" if blocking else "auto", "reasons": reasons}
