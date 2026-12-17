"""OCRia-nano engine. The real weights are pulled at image build; here LiteParse runs with its Tesseract backend so the
engine's grouping, routing and cross-check are tested without downloading anything."""
from pathlib import Path

import pytest

liteparse = pytest.importorskip("liteparse")

from codingict.ingest import ocria                                   # noqa: E402
from codingict.ingest.pipeline import process                        # noqa: E402

PNG = Path(__file__).parent / "fixtures" / "synthetic_hindi_note.png"


@pytest.fixture(autouse=True)
def lp_tesseract(monkeypatch):
    if not ocria.TESSDATA:
        pytest.skip("no local tessdata")
    monkeypatch.setenv("CODINGICT_OCRIA_BACKEND", "tesseract")


def test_engine_reads_lines_with_boxes_and_confidence():
    r = ocria.OcriaEngine().analyse(PNG.read_bytes(), "note.png")
    texts = [b["text"] for b in r["blocks"]]
    assert texts[0] == "SYNTHETIC DEMO DATA" and any("सुनीता" in t for t in texts)
    assert all(len(b["bbox"]) == 4 and b["end"] > b["start"] for b in r["blocks"])
    assert r["quality"]["script"]["language"] == "hi" and r["engine"] == "liteparse-tesseract"


def test_pipeline_routes_hindi_and_cross_checks():
    r = process(PNG.read_bytes(), "note.png", engine="ocria_check")
    assert r["layout"]["engine"] == "liteparse-tesseract" and r["cross_check"]["engine"] == "tesseract-layout"
    assert r["route"] == "human_review" and any("Hindi" in x for x in r["reasons"])


def test_status_without_weights(monkeypatch):
    monkeypatch.setenv("CODINGICT_OCRIA_BACKEND", "ocria-nano")
    s = ocria.status()
    if not s["model_pulled"]:
        assert not s["available"] and "pull" in s["why_not"]
        with pytest.raises(ValueError):
            ocria.OcriaEngine().analyse(PNG.read_bytes(), "note.png")
