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
    confs = [c / 100 if c > 1 else c for c in confs]          # the basic engine reports 0-100, the layout engine 0-1
    low = [c for c in confs if c < 0.80]
    if confs and len(low) > max(1, len(confs) // 10):
        reasons.append(f"OCR confidence under 80% on {len(low)} of {len(confs)} lines")
    if meta["malware_scan"] == "not_scanned":
        reasons.append("no malware scanner configured")
    if rec.get("checks", {}).get("lines_without_source"):
        reasons.append(f"{rec['checks']['lines_without_source']} bill line(s) could not be traced to the page")
    blocking = [r for r in reasons if not r.startswith("no malware scanner")]
    return {"file": meta, "stored": stored, "text": lay["text"], "layout": {"engine": lay["engine"], "limits": lay["limits"], "quality": q, "fields": lay.get("fields", [])},
            "class": cls, "record": rec, "route": "human_review" if blocking else "auto", "reasons": reasons}
