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
