import shutil
import subprocess
from pathlib import Path

import pytest

from codingict.ingest import layout
from codingict.ingest.assemble import identity
from codingict.ingest.layout import script_of

PNG = Path(__file__).parent / "fixtures" / "synthetic_hindi_note.png"
HAS_HIN = bool(shutil.which("tesseract")) and "hin" in subprocess.run(
    ["tesseract", "--list-langs"], capture_output=True, text=True).stdout.split() if shutil.which("tesseract") else False


def test_script_detection():
    assert script_of("Patient name: Asha")["language"] == "en"
    assert script_of("रोगी का नाम: सुनीता शर्मा")["language"] == "hi"
    assert script_of("Diagnosis: dengue fever, डेंगू")["language"] == "mixed"


def test_hindi_labels_give_identity():
    i = identity("रोगी का नाम: सुनीता शर्मा\nयूएचआईडी: DH-551234\nभर्ती की तारीख: 12/11/2026")
    assert i["name"] == "सुनीता शर्मा" and i["hospital_id"] == "DH-551234" and i["admission"] == "2026-11-12"


@pytest.mark.skipif(not HAS_HIN, reason="Tesseract Hindi language pack not installed")
def test_hindi_scan_is_read_and_sent_to_a_person():
    from codingict.ingest import process
    r = process(PNG.read_bytes(), "synthetic_hindi_note.png")
    assert "सुनीता" in r["text"] and r["layout"]["quality"]["script"]["language"] == "hi"
    assert r["route"] == "human_review" and any("Hindi" in x for x in r["reasons"])


def test_handwriting_is_flagged_not_guessed(monkeypatch):
    if not shutil.which("tesseract"):
        pytest.skip("no tesseract")
    lines = [{"text": "pt c/o fvr 3d", "bbox": [0, 0, 10, 10], "confidence": 0.41},
             {"text": "Rx PCM", "bbox": [0, 12, 10, 20], "confidence": 0.52},
             {"text": "rv 2d", "bbox": [0, 22, 10, 30], "confidence": 0.47}]
    monkeypatch.setattr(layout, "_ocr_lines", lambda png: lines)
    monkeypatch.setattr(layout, "_osd_rotation", lambda png: 0)
    from codingict.ingest import process
    r = process(PNG.read_bytes(), "scan.png")
    assert r["layout"]["quality"]["likely_handwritten"] and r["route"] == "human_review"
    assert any("handwritten" in x for x in r["reasons"])
