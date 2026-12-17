"""Document intake: type sniffing, text/scan/DOCX/CSV extraction and the quality lamp.

Fixtures are built in memory from synthetic text only. OCR tests are skipped where the
tesseract or poppler binaries are missing, so the suite still runs on a bare machine."""
import io
import shutil

import pytest

from codingict import intake

NOTE = ("Chief complaint: cough and fever for three days. Exam: lungs clear, temperature 38.4 C. "
        "Assessment: acute bronchitis. Plan: rest, fluids, follow up in one week.")
needs_ocr = pytest.mark.skipif(not (shutil.which("tesseract") and shutil.which("pdftoppm")), reason="OCR binaries not installed")


def _text_pdf(text: str) -> bytes:
    """A minimal one-page PDF with a real text layer."""
    esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 11 Tf 40 760 Td ({esc}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, x)
    return out


def _image(text: str, fmt="PNG", size=(1400, 360)) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype("DejaVuSans.ttf", 30)      # found on Linux; Windows and macOS fall back below
    except OSError:
        f = ImageFont.load_default(size=30)
    y = 20
    for line in text.split("\n"):
        d.text((30, y), line, fill="black", font=f)
        y += 50
    b = io.BytesIO()
    im.save(b, fmt)
    return b.getvalue()


def _docx() -> bytes:
    import docx
    d = docx.Document()
    d.add_paragraph(NOTE)
    t = d.add_table(rows=1, cols=2)
    t.rows[0].cells[0].text, t.rows[0].cells[1].text = "BP", "128/82"
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def test_sniff_uses_bytes_not_name():
    assert intake.sniff(_text_pdf("x"), "note.txt") == "pdf"
    assert intake.sniff(b"hello world", "a.pdf") == "txt"
    assert intake.sniff(_image("hi"), "n.txt") == "png"
    assert intake.sniff(_docx(), "x.bin") == "docx"


def test_binary_and_foreign_zip_rejected():
    with pytest.raises(intake.IntakeError):
        intake.sniff(b"\x7fELF\x00\x00\x00binary", "x.txt")
    import zipfile
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("a.txt", "x")
    with pytest.raises(intake.IntakeError):
        intake.sniff(b.getvalue(), "x.zip")


def test_empty_and_oversize():
    with pytest.raises(intake.IntakeError):
        intake.extract_document(b"")
    with pytest.raises(intake.IntakeError):
        intake.extract_document(b"a" * (intake.MAX_BYTES + 1))


def test_plain_text_green():
    r = intake.extract_document(NOTE.encode(), "n.txt")
    assert r["quality"]["status"] == "green" and "bronchitis" in r["text"]


def test_short_text_is_red():
    r = intake.extract_document(b"ok", "n.txt")
    assert r["quality"]["status"] == "red"
    assert r["quality"]["findings"][0]["id"] == "no-readable-text"


def test_latin1_is_amber():
    r = intake.extract_document((NOTE + " caf\xe9").encode("latin-1"), "n.txt")
    assert r["quality"]["status"] == "amber"
    assert any(f["id"] == "odd-encoding" for f in r["quality"]["findings"])


def test_text_pdf_read_without_ocr():
    r = intake.extract_document(_text_pdf(NOTE), "n.pdf")
    assert r["kind"] == "pdf" and "bronchitis" in r["text"]
    assert r["pages"][0]["method"] == "text" and r["quality"]["status"] == "green"


def test_corrupt_pdf_is_a_clear_error():
    with pytest.raises(intake.IntakeError):
        intake.extract_document(b"%PDF-1.4\nnot really a pdf", "n.pdf")


def test_docx_text_and_tables():
    r = intake.extract_document(_docx(), "n.docx")
    assert "bronchitis" in r["text"] and "128/82" in r["text"]


@needs_ocr
def test_image_ocr_reads_note():
    r = intake.extract_document(_image("Assessment: acute bronchitis\nPlan: rest and fluids\nFollow up in one week please"), "scan.png")
    assert "bronchitis" in r["text"].lower()
    assert r["pages"][0]["method"] == "ocr" and r["pages"][0]["confidence"] > 70
    assert any(f["id"] == "read-by-ocr" for f in r["quality"]["findings"])


@needs_ocr
def test_scanned_pdf_falls_back_to_ocr():
    from PIL import Image
    im = Image.open(io.BytesIO(_image("Assessment: acute bronchitis\nPlan: rest and fluids\nFollow up in one week please"))).convert("RGB")
    b = io.BytesIO()
    im.save(b, "PDF", resolution=150)
    r = intake.extract_document(b.getvalue(), "scan.pdf")
    assert r["pages"][0]["method"] == "ocr" and "bronchitis" in r["text"].lower()


@needs_ocr
def test_blank_scan_is_red():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (800, 600), "white").save(b, "PNG")
    r = intake.extract_document(b.getvalue(), "blank.png")
    assert r["quality"]["status"] == "red"


@needs_ocr
def test_noisy_scan_is_not_green():
    import random
    from PIL import Image
    im = Image.open(io.BytesIO(_image("Assessment: acute bronchitis\nPlan: rest and fluids\nFollow up in one week please"))).convert("L")
    px = im.load()
    rnd = random.Random(1)
    for _ in range(int(im.width * im.height * 0.35)):
        px[rnd.randrange(im.width), rnd.randrange(im.height)] = rnd.choice((0, 255))
    b = io.BytesIO()
    im.save(b, "PNG")
    assert intake.extract_document(b.getvalue(), "noisy.png")["quality"]["status"] in ("amber", "red")


def test_csv_finds_note_column_and_flags_short_rows():
    csv_ = f"encounter_id,specialty,note\nE1,cardiology,\"{NOTE}\"\nE2,,ok\n".encode()
    r = intake.parse_csv(csv_)
    assert r["note_column"] == "note" and r["count"] == 2 and r["usable"] == 1
    assert r["rows"][0]["encounter_id"] == "E1" and r["rows"][1]["status"] == "red"
    assert r["quality"]["status"] == "amber"


def test_csv_picks_longest_column_when_unnamed_and_semicolons():
    csv_ = f"a;b\n1;\"{NOTE}\"\n2;\"{NOTE}\"\n".encode()
    r = intake.parse_csv(csv_)
    assert r["note_column"] == "b" and r["usable"] == 2


def test_csv_row_cap_and_duplicate_ids():
    rows = "\n".join(f"E1,\"{NOTE}\"" for _ in range(intake.MAX_CSV_ROWS + 5))
    r = intake.parse_csv(("encounter_id,note\n" + rows).encode())
    assert r["count"] == intake.MAX_CSV_ROWS and r["truncated"]
    ids = {f["id"] for f in r["quality"]["findings"]}
    assert {"truncated", "duplicate-ids"} <= ids


def test_csv_rejected_by_document_endpoint_path():
    with pytest.raises(intake.IntakeError):
        intake.extract_document(b"encounter_id,note\nE1,x\n", "x.csv")


# ---- HTTP
def _client():
    from fastapi.testclient import TestClient
    from codingict.api import app
    return TestClient(app)


def test_http_document_and_limits():
    c = _client()
    assert c.get("/intake/limits").json()["max_pages"] == intake.MAX_PAGES
    r = c.post("/intake/document?filename=n.txt", content=NOTE.encode())
    assert r.status_code == 200 and r.json()["quality"]["status"] == "green"
    assert c.post("/intake/document", content=b"\x00\x01\x02binary").status_code == 422


def test_http_oversize_is_413():
    c = _client()
    assert c.post("/intake/document", content=b"a" * (intake.MAX_BYTES + 10)).status_code == 413


def test_http_csv():
    c = _client()
    r = c.post("/intake/csv", content=f"id,note\nE1,\"{NOTE}\"\n".encode())
    assert r.status_code == 200 and r.json()["usable"] == 1
