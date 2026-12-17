import csv
import hashlib
import io
from pathlib import Path

import pytest

from codingict.ingest import Rejected, process
from codingict.ingest.classify import classify

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "data" / "demo"


def _notes(n=10):
    rows = list(csv.DictReader(io.StringIO((DEMO / "notes.csv").read_text())))
    return [r["note"] for r in rows[:n]]


def test_D1_unsafe_files_are_rejected_and_nothing_is_stored(tmp_path):
    bad = [(b"", "a.txt"), (b"MZ\x90\x00\x03\x00binary", "x.exe"), (b"%PDF-1.4 fake", "note.txt"),
           (b"hello note EICAR-STANDARD-ANTIVIRUS-TEST-FILE", "n.txt"), (b"plain text", "scan.png"),
           (b"PK\x03\x04notreallyzip", "a.docx")]
    for data, name in bad:
        with pytest.raises(Rejected):
            process(data, name, store_root=tmp_path)
    assert not (tmp_path / "originals").exists()


def test_D2_original_is_stored_once_unchanged_and_read_only(tmp_path):
    data = (DEMO / "bills" / "bill_1.txt").read_bytes()
    r1 = process(data, "bill_1.txt", store_root=tmp_path)
    r2 = process(data, "bill_1.txt", store_root=tmp_path)
    p = Path(r1["stored"])
    assert r1["stored"] == r2["stored"] and p.read_bytes() == data
    assert hashlib.sha256(p.read_bytes()).hexdigest() == r1["file"]["sha256"]
    assert not (p.stat().st_mode & 0o222)                 # no write bit


def test_D3_class_accuracy_on_the_labelled_fixture_set():
    fixture = [(t, "clinical_note") for t in _notes(10)] + \
              [((DEMO / "bills" / f"bill_{i}.txt").read_text(), "invoice") for i in range(1, 6)] + [
        ("DISCHARGE SUMMARY\nHospital course: uneventful. Condition at discharge: stable. Date of discharge: 3/1/2027", "discharge_summary"),
        ("Policy schedule. Sum insured 300000. Co-pay 10%. Waiting period 2 years. Exclusions: cosmetic.", "policy"),
        ("Rx\nTab. Metformin 500 mg BD\nTab. Amlodipine 5 mg OD", "prescription"),
        ("Specimen: blood. HbA1c 8.2 % Reference range 4.0-5.6. Creatinine 1.1 mg/dL", "lab_report"),
        ("Cashless pre-authorisation request. Approved amount 50,000. Enhancement may be requested.", "authorisation")]
    got = [classify(t)["label"] for t, _ in fixture]
    acc = sum(g == w for g, (_, w) in zip(got, fixture)) / len(fixture)
    per = {}
    for g, (_, w) in zip(got, fixture):
        per.setdefault(w, []).append(g == w)
    assert acc >= 0.9, {k: sum(v) / len(v) for k, v in per.items()}


def test_bill_lines_keep_page_provenance(tmp_path):
    r = process((DEMO / "bills" / "bill_1.txt").read_bytes(), "bill_1.txt", store_root=tmp_path, expect="invoice")
    assert r["class"]["label"] == "invoice"
    items = r["record"]["bill"]["items"]
    assert items and all(i["source"] and i["source"]["page"] == 1 for i in items)


def test_D4_low_confidence_goes_to_a_person():
    vague = b"Patient called. Will follow up next week regarding the forms and the amount."
    r = process(vague, "msg.txt")
    assert r["route"] == "human_review" and any("unclear" in x for x in r["reasons"])
    r = process(_notes(1)[0].encode(), "note.txt", expect="invoice")
    assert r["route"] == "human_review" and any("expected a invoice" in x for x in r["reasons"])
    ok = process(_notes(1)[0].encode(), "note.txt", expect="clinical_note")
    assert ok["route"] == "auto" and "no malware scanner configured" in ok["reasons"]
