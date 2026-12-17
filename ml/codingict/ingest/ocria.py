"""OCRia-nano (LlamaIndex) through LiteParse: a small CPU model set for printed text, tables and page layout.

What the maker says it does not do, and how CodingICT handles it:
  - handwriting (including doctors' cursive): not claimed for Nano. Pages that read with low confidence are flagged as
    likely handwritten and go to a person; the vision reader (engine 'both') is the better reader for them.
  - Hindi / Devanagari: not named among its scripts. Hindi pages are also flagged for a person; the Tesseract reader
    with the Hindi pack stays available.
  - licence: the model weights have their own licence (free under a revenue/funding threshold, commercial licence
    above it). LiteParse itself is Apache 2.0. Check the licence before production use.

Settings: CODINGICT_OCRIA_BACKEND = ocria-nano (default) | tesseract (LiteParse with local Tesseract data, for tests).
Install: pip install liteparse && lit models pull ocria-nano
"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

TESSDATA = os.environ.get("TESSDATA_PREFIX") or next((p for p in ("/usr/share/tesseract-ocr/5/tessdata",
                                                                  "/usr/share/tesseract-ocr/4.00/tessdata") if Path(p).is_dir()), None)


def status() -> dict:
    try:
        import liteparse  # noqa: F401
        from liteparse import models
    except ImportError:
        return {"available": False, "why_not": "liteparse is not installed"}
    try:
        names = [str(m) for m in models.list()]
    except Exception as e:  # a broken model cache must not break the engine list
        return {"available": False, "why_not": f"model list failed: {e}"}
    pulled = any("ocria" in n.lower() for n in names)
    backend = os.environ.get("CODINGICT_OCRIA_BACKEND", "ocria-nano")
    ok = pulled or backend == "tesseract"
    return {"available": ok, "backend": backend, "model_pulled": pulled,
            "why_not": None if ok else "OCRia-nano weights not pulled (lit models pull ocria-nano)"}


def _lines(items: list, page: int) -> list[dict]:
    """Group LiteParse text items into reading-order lines (top to bottom, then left to right)."""
    rows: list[list] = []
    for it in sorted(items, key=lambda t: (t.y + t.height / 2, t.x)):
        mid = it.y + it.height / 2
        if rows:
            last = rows[-1]
            lm = sum(t.y + t.height / 2 for t in last) / len(last)
            lh = max(t.height for t in last)
            if abs(mid - lm) <= 0.6 * max(lh, it.height):
                last.append(it)
                continue
        rows.append([it])
    out = []
    for r in rows:
        r.sort(key=lambda t: t.x)
        confs = [t.confidence for t in r if t.confidence is not None]
        out.append({"page": page, "text": " ".join(t.text.strip() for t in r if t.text.strip()),
                    "bbox": [round(min(t.x for t in r), 1), round(min(t.y for t in r), 1),
                             round(max(t.x + t.width for t in r), 1), round(max(t.y + t.height for t in r), 1)],
                    "confidence": round(sum(confs) / len(confs), 3) if confs else None,
                    "method": "ocr" if confs else "text"})
    return [l for l in out if l["text"]]


class OcriaEngine:
    name = "ocria-nano"

    def __init__(self, backend: str | None = None):
        self.backend = backend or os.environ.get("CODINGICT_OCRIA_BACKEND", "ocria-nano")

    def _parser(self, markdown: bool):
        from liteparse import LiteParse
        kw = {"ocr_backend": self.backend}
        if self.backend == "tesseract" and TESSDATA:
            kw.update(tessdata_path=TESSDATA, ocr_language="eng+hin")
        if markdown:
            kw["output_format"] = "markdown"
        return LiteParse(**kw)

    def analyse(self, data: bytes, filename: str) -> dict:
        st = status()
        if not st["available"]:
            raise ValueError(f"OCRia-nano is not available: {st['why_not']}")
        from ..intake import sniff
        from .layout import _KV, BasicEngine, script_of
        if sniff(data, filename) not in ("pdf", "png", "jpeg", "tiff"):
            return BasicEngine().analyse(data, filename)        # text and Word files keep their exact text
        suffix = Path(filename or "upload").suffix.lower() or ".pdf"
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / f"doc{suffix}"
            p.write_bytes(data)
            res = self._parser(False).parse(str(p))
            try:
                md = self._parser(True).parse(str(p)).text
            except Exception:
                md = ""
        blocks, fields, text = [], [], ""
        for pg in res.pages:
            for ln in _lines(pg.text_items, pg.page_num):
                if text:
                    text += "\n"
                start = len(text); text += ln["text"]
                blocks.append({**ln, "start": start, "end": len(text)})
                m = _KV.match(ln["text"])
                if m:
                    fields.append({"key": m.group(1).strip(), "value": m.group(2).strip(), "page": ln["page"],
                                   "bbox": ln["bbox"], "confidence": ln["confidence"]})
        confs = [b["confidence"] for b in blocks if b["confidence"] is not None]
        low = sum(c < 0.8 for c in confs)
        mean = round(sum(confs) / len(confs), 3) if confs else None
        handwritten = bool(confs) and mean is not None and mean < 0.65 and low >= max(2, len(confs) // 2)
        quality = {"status": "green" if blocks and not low else "amber" if blocks else "red", "mean_confidence": mean,
                   "low_confidence_lines": low, "script": script_of(text), "likely_handwritten": handwritten,
                   "tables": sum(1 for l in md.splitlines() if l.strip().startswith("|")) and md.count("\n|---") or 0}
        return {"engine": f"{self.name}" if self.backend == "ocria-nano" else f"liteparse-{self.backend}",
                "text": text, "blocks": blocks, "fields": fields, "quality": quality, "markdown": md, "pages": [],
                "limits": ["boxes are per line in 72-dpi page units", "handwriting and Hindi are not claimed by the maker",
                           "model weights have their own licence"]}
