"""The India rate importer: spreadsheets with the header lower down, PDFs as text lines, review files, and the
India rule pack reading what it writes."""
import csv
import importlib.util
import io
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("imp", ROOT / "scripts" / "import_india_rates.py")
imp = importlib.util.module_from_spec(spec); spec.loader.exec_module(imp)


def _xlsx(tmp_path, rows):
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "HBP"
    for r in rows:
        ws.append(r)
    p = tmp_path / "hbp.xlsx"; wb.save(p); return p


def test_spreadsheet_with_title_rows_and_a_bad_row(tmp_path):
    p = _xlsx(tmp_path, [["SYNTHETIC DEMO SCHEDULE"], [], ["Specialty", "Package Code", "Package Name", "Rate (in Rs.)"],
                         ["General Medicine", "MG001A", "Acute febrile illness", "1,800"],
                         ["General Surgery", "SG010A", "Appendicectomy", 18000],
                         ["General Surgery", "SG010A", "Appendicectomy (repeat)", 19000],
                         ["General Surgery", "SG011A", "Hernia repair", "as per actuals"]])
    out = tmp_path / "out"
    assert imp.main([str(p), "--program", "pmjay", "--out", str(out)]) == 0
    rows = list(csv.DictReader((out / "pmjay_packages.csv").open()))
    assert [(r["package_code"], float(r["rate_inr"]), r["category"]) for r in rows] == \
        [("MG001A", 1800.0, "General Medicine"), ("SG010A", 18000.0, "General Surgery")]
    review = list(csv.DictReader((out / "pmjay_packages.review.csv").open()))
    assert {r["why"].split(";")[0] for r in review} == {"no code, name or numeric rate", "code also on row 5"}


def test_the_rule_pack_reads_the_written_file(tmp_path, monkeypatch):
    p = _xlsx(tmp_path, [["Package Code", "Package Name", "Rate"], ["MG001A", "Acute febrile illness", 1800]])
    out = tmp_path / "out"
    imp.main([str(p), "--program", "pmjay", "--out", str(out)])
    from codingict.policies import india
    rows = india.load_packages("pmjay", out / "pmjay_packages.csv")
    assert rows and rows[0]["package_code"] == "MG001A"


def test_pdf_lines(tmp_path, monkeypatch):
    text = "SYNTHETIC CGHS RATE LIST\n1 Consultation OPD 350 400\n2 Room rent general ward per day 1,000 1,150\nNotes: rates in Rs\n7 Unclear item\n"
    # the PDF text reader is the app's own; here a stand-in hands the line parser known text
    import sys, types
    fake = types.ModuleType("codingict.intake"); fake.extract_document = lambda data, name: {"text": text}
    monkeypatch.setitem(sys.modules, "codingict.intake", fake)
    spec2 = importlib.util.spec_from_file_location("imp2", ROOT / "scripts" / "import_india_rates.py")
    imp2 = importlib.util.module_from_spec(spec2); spec2.loader.exec_module(imp2)
    pdf = tmp_path / "cghs.pdf"; pdf.write_bytes(b"%PDF-1.4 synthetic")
    good, review = imp2._from_pdf(pdf, 2, "cghs.pdf")             # 2 = the non-NABH rate, second from the right
    assert [(g["package_code"], g["package_name"], g["rate_inr"]) for g in good] == \
        [("1", "Consultation OPD", 350.0), ("2", "Room rent general ward per day", 1000.0)]
    assert any("not both" in r["why"] for r in review)
