"""secure -> layout -> classify -> normalise, and the route."""
from __future__ import annotations

from pathlib import Path

from .classify import classify
from .layout import LayoutEngine, default_engine
from .normalise import normalise
from .secure import check, store_original


def _choose(engine) -> tuple:
    """engine: an object, or "auto" | "tesseract" | "llm" | "both" | "ocria" | "ocria_check".
    ocria_check reads with OCRia-nano and cross-checks against Tesseract, so disagreement (often cursive) goes to a person."""
    from .layout import BasicEngine, TesseractEngine
    from .llm_ocr import LlmVisionEngine
    if engine is None or engine == "auto":
        import os
        want = os.environ.get("CODINGICT_OCR_DEFAULT", "ocria_check").lower()
        if want in ("ocria", "ocria_check"):
            from .ocria import OcriaEngine, status
            if status()["available"]:                   # weights pulled: OCRia-nano reads, Tesseract cross-checks
                return OcriaEngine(), (TesseractEngine() if want == "ocria_check" else None)
        return default_engine(), None
    if engine == "tesseract":
        return TesseractEngine(), None
    if engine == "basic":
        return BasicEngine(), None
    if engine == "llm":
        return LlmVisionEngine(), None
    if engine == "both":
        return TesseractEngine(), LlmVisionEngine()
    if engine in ("ocria", "ocria_check"):
        from .ocria import OcriaEngine
        return OcriaEngine(), (TesseractEngine() if engine == "ocria_check" else None)
    if isinstance(engine, str):
        raise ValueError("engine must be auto, tesseract, llm, both, ocria or ocria_check")
    return engine, None


def process(data: bytes, filename: str, store_root: Path | None = None, engine=None,
            expect: str | None = None, min_agreement: float = 0.9) -> dict:
    """Raises secure.Rejected for an unsafe file (nothing stored). Otherwise returns the record and its route."""
    meta = check(data, filename)
    stored = str(store_original(store_root, data, meta["sha256"])) if store_root else None
    primary, second = _choose(engine)
    lay = primary.analyse(data, filename)
    cross = None
    if second is not None:
        from .llm_ocr import agreement
        other = second.analyse(data, filename)
        cross = {"engine": other["engine"], "agreement": round(agreement(lay["text"], other["text"]), 3), "text": other["text"],
                 "fields": other.get("fields", [])}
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
    if q.get("likely_handwritten"):
        reasons.append("looks handwritten: most lines read below 65% confidence; a person must confirm the text "
                       "(the vision reader, engine 'both', reads handwriting better than Tesseract)")
    if (q.get("script") or {}).get("language") in ("hi", "mixed"):
        reasons.append("contains Hindi text: confirm the reading before coding")
    if lay["engine"].startswith("llm-vision") and cross is None:
        reasons.append("read by a vision model only, not cross-checked; use engine 'both' to compare with Tesseract")
    if cross and cross["agreement"] < min_agreement:
        reasons.append(f"the two OCR readings agree on only {cross['agreement']:.0%} of words")
    blocking = [r for r in reasons if not r.startswith("no malware scanner")]
    return {"file": meta, "stored": stored, "text": lay["text"], "layout": {"engine": lay["engine"], "limits": lay["limits"], "quality": q, "fields": lay.get("fields", []),
                                                        "pages": lay.get("pages", []), "markdown": lay.get("markdown"), "blocks": [{k: b[k] for k in ("page", "start", "end", "bbox", "confidence")} for b in lay["blocks"]]},
            "class": cls, "record": rec, "cross_check": cross, "route": "human_review" if blocking else "auto", "reasons": reasons}
