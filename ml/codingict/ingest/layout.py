"""Layout behind an interface, so a stronger engine (layout-aware OCR, a cloud document service) can replace the
default without changing callers.

An engine returns pages of blocks: {page, text, bbox|None, confidence|None, method}. The default engine wraps the
existing intake reader: text PDFs and Word give exact text with no boxes; scans go through Tesseract when installed.
"""
from __future__ import annotations

from typing import Protocol

from ..intake import extract_document


class LayoutEngine(Protocol):
    name: str

    def analyse(self, data: bytes, filename: str) -> dict: ...


class BasicEngine:
    name = "basic"

    def analyse(self, data: bytes, filename: str) -> dict:
        doc = extract_document(data, filename)
        blocks = []
        for off, pg in zip(doc["page_offsets"], doc["pages"]):
            blocks.append({"page": off["page"], "text": doc["text"][off["start"]:off["end"]], "start": off["start"],
                           "end": off["end"], "bbox": None, "confidence": pg.get("confidence"), "method": pg.get("method")})
        return {"engine": self.name, "text": doc["text"], "blocks": blocks, "quality": doc["quality"],
                "ocr_available": doc["ocr_available"],
                "limits": ["no bounding boxes", "no table structure", "no rotation or deskew beyond the OCR engine's own"]}


def default_engine() -> LayoutEngine:
    return BasicEngine()


# --------------------------------------------------------------------------- OCR engine with boxes
import re as _re
import shutil as _shutil
import subprocess as _sp
import tempfile as _tf
from pathlib import Path as _P

_KV = _re.compile(r"^\s*([A-Za-z][A-Za-z /().-]{1,40}?)\s*[:#]\s*(\S.*)$")


def _osd_rotation(png: _P) -> int:
    """Degrees to rotate clockwise so the text is upright (0 when unknown or OSD data is missing)."""
    r = _sp.run(["tesseract", str(png), "stdout", "--psm", "0"], capture_output=True, text=True, timeout=60, check=False)
    m = _re.search(r"Rotate:\s*(\d+)", r.stdout or "")
    c = _re.search(r"Orientation confidence:\s*([\d.]+)", r.stdout or "")
    return int(m.group(1)) if m and c and float(c.group(1)) >= 2.0 else 0


def ocr_langs() -> str:
    """Languages for OCR: CODINGICT_OCR_LANGS (e.g. 'eng+hin'), else English plus Hindi when the Hindi pack is installed."""
    import os
    want = os.environ.get("CODINGICT_OCR_LANGS")
    if want:
        return want
    try:
        r = _sp.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=20, check=False)
        have = set((r.stdout or "").split())
    except (OSError, _sp.SubprocessError):
        have = set()
    return "eng+hin" if "hin" in have else "eng"


_DEVANAGARI = _re.compile(r"[\u0900-\u097F]")


def script_of(text: str) -> dict:
    letters = [ch for ch in text if ch.isalpha()]
    dev = sum(1 for ch in letters if _DEVANAGARI.match(ch))
    share = dev / len(letters) if letters else 0.0
    return {"devanagari_share": round(share, 3), "language": "hi" if share > 0.5 else "mixed" if share > 0.05 else "en"}


def _ocr_lines(png: _P) -> list[dict]:
    r = _sp.run(["tesseract", str(png), "stdout", "-l", ocr_langs(), "--psm", "3", "tsv"], capture_output=True, text=True,
                timeout=120, check=False)
    if r.returncode != 0:
        raise RuntimeError("the OCR engine could not read this image")
    lines: dict[tuple, dict] = {}
    for row in r.stdout.splitlines()[1:]:
        c = row.split("\t")
        if len(c) < 12 or c[0] != "5" or not c[11].strip() or float(c[10]) < 0:
            continue
        key = (int(c[2]), int(c[3]), int(c[4]))
        x, y, w, h, conf = int(c[6]), int(c[7]), int(c[8]), int(c[9]), float(c[10])
        L = lines.setdefault(key, {"words": [], "confs": [], "box": [x, y, x + w, y + h]})
        L["words"].append(c[11].strip()); L["confs"].append(conf)
        b = L["box"]; L["box"] = [min(b[0], x), min(b[1], y), max(b[2], x + w), max(b[3], y + h)]
    out = []
    for key in sorted(lines, key=lambda k: (lines[k]["box"][1], lines[k]["box"][0])):   # reading order: top to bottom
        L = lines[key]
        out.append({"text": " ".join(L["words"]), "bbox": L["box"], "confidence": round(sum(L["confs"]) / len(L["confs"]) / 100, 3)})
    return out


def _preview(page: int, png: _P, width: int = 900) -> dict:
    """The upright page as a small JPEG, so a reviewer can see each OCR box on the page it came from.
    Boxes stay in the full-size pixel frame; width/height here are that frame, the image is only scaled."""
    import base64
    import io
    from PIL import Image
    with Image.open(png) as im:
        w, h = im.size
        small = im.convert("L")
        if w > width:
            small = small.resize((width, round(h * width / w)))
        b = io.BytesIO()
        small.save(b, "JPEG", quality=70)
    return {"page": page, "width": w, "height": h, "image": "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()}


class TesseractEngine:
    """Scans and images: upright the page (orientation detection), OCR it, and keep a box and confidence per line,
    plus 'Label: value' fields. Text PDFs and Word files still use the exact text layer (BasicEngine)."""
    name = "tesseract-layout"

    def analyse(self, data: bytes, filename: str) -> dict:
        from ..intake import _open_image, _render_pdf_pages, sniff
        kind = sniff(data, filename)
        if kind in ("png", "jpeg", "tiff"):
            images = list(enumerate(_open_image(data), 1))
        elif kind == "pdf":
            base = BasicEngine().analyse(data, filename)
            if all(b["method"] == "text" and len(b["text"]) >= 40 for b in base["blocks"]):
                return base
            images = _render_pdf_pages(data, [b["page"] for b in base["blocks"]])
        else:
            return BasicEngine().analyse(data, filename)
        blocks, fields, text, rotations, pages = [], [], "", {}, []
        with _tf.TemporaryDirectory() as d:
            for page, im in images:
                p = _P(d) / f"p{page}.png"
                im.convert("L").save(p)
                rot = _osd_rotation(p)
                if rot:
                    im.convert("L").rotate(-rot, expand=True).save(p)
                    rotations[page] = rot
                pages.append(_preview(page, p))
                for ln in _ocr_lines(p):
                    if text:
                        text += "\n"
                    start = len(text); text += ln["text"]
                    blocks.append({"page": page, "text": ln["text"], "start": start, "end": len(text), "bbox": ln["bbox"],
                                   "confidence": ln["confidence"], "method": "ocr"})
                    m = _KV.match(ln["text"])
                    if m:
                        fields.append({"key": m.group(1).strip(), "value": m.group(2).strip(), "page": page, "bbox": ln["bbox"],
                                       "confidence": ln["confidence"]})
        confs = [b["confidence"] for b in blocks]
        low = sum(c < 0.8 for c in confs)
        mean = round(sum(confs) / len(confs), 3) if confs else None
        # Printed text reads at high confidence; handwriting typically leaves most lines low. Flag it, never guess.
        handwritten = bool(confs) and mean is not None and mean < 0.65 and low >= max(2, len(confs) // 2)
        quality = {"status": "green" if blocks and not low else "amber" if blocks else "red",
                   "mean_confidence": mean, "low_confidence_lines": low, "rotated_pages": rotations,
                   "languages": ocr_langs(), "script": script_of(text), "likely_handwritten": handwritten}
        return {"engine": self.name, "text": text, "blocks": blocks, "fields": fields, "quality": quality, "ocr_available": True,
                "pages": pages,
                "limits": ["boxes are per line, not per word", "no table structure", "small skew is left to the OCR engine"]}


def _default() -> LayoutEngine:
    return TesseractEngine() if _shutil.which("tesseract") else BasicEngine()


default_engine = _default  # noqa: F811
