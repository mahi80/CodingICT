import io
import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from codingict.ingest import process
from codingict.ingest.layout import TesseractEngine

pytestmark = pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract not installed")
BILL = (Path(__file__).resolve().parents[2] / "data/demo/bills/bill_1.txt").read_text().splitlines()[:14]


def _scan(lines, rotate=0) -> bytes:
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 28)
    im = Image.new("L", (1500, 60 + 48 * len(lines)), 255)
    d = ImageDraw.Draw(im)
    for i, l in enumerate(lines):
        d.text((40, 30 + i * 48), l, fill=0, font=font)
    if rotate:
        im = im.rotate(rotate, expand=True, fillcolor=255)
    b = io.BytesIO(); im.save(b, "PNG"); return b.getvalue()


def test_scanned_bill_gets_line_boxes_fields_and_reads_as_invoice(tmp_path):
    r = process(_scan(BILL), "bill.png", store_root=tmp_path, expect="invoice")
    assert r["layout"]["engine"] == "tesseract-layout" and r["class"]["label"] == "invoice"
    lay = TesseractEngine().analyse(_scan(BILL), "bill.png")
    assert all(len(b["bbox"]) == 4 and 0 <= b["confidence"] <= 1 for b in lay["blocks"])
    assert lay["blocks"] == sorted(lay["blocks"], key=lambda b: b["bbox"][1])           # top-to-bottom reading order
    keys = {f["key"].lower() for f in lay["fields"]}
    assert {"patient name", "uhid"} <= keys
    amounts = [i["amount"] for i in r["record"]["bill"]["items"]]
    assert 13500.0 in amounts and 2500.0 in amounts


def test_sideways_scan_is_turned_upright_before_reading():
    lay = TesseractEngine().analyse(_scan(BILL, rotate=90), "bill.png")
    assert lay["quality"]["rotated_pages"] == {1: 90} or lay["quality"]["rotated_pages"] == {1: 270}
    assert "Room Rent" in lay["text"]
