"""Patient bundle (one zip per patient): safe unpacking, one case for the patient, Excel bills, the quality report."""
from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

import openpyxl
import pytest
from fastapi.testclient import TestClient

from codingict import api
from codingict.ingest import bundle
from codingict.ingest.bundle import BundleError, bundle_identity, differs, parse_date, unpack

DISCHARGE = """SYNTHETIC DEMO DATA
Discharge Summary
Patient Name: Asha Verma   Age: 52 F
UHID: DH-204511
Date of Admission: 11/11/2026
Date of Discharge: 14/11/2026
Hospital course: treated for community acquired pneumonia. Condition at discharge stable.
Discharge medications: amoxicillin."""
BILL = """SYNTHETIC DEMO DATA
Final bill
Patient Name: Mrs. Asha Verma
UHID: DH-204511
Date of Admission: 11/11/2026
Room Rent (3 days) 13,500.00
Pharmacy 2,000.00
Grand Total 15,500.00"""
LAB = """SYNTHETIC DEMO DATA
Lab report
Reference range shown per test. Specimen: blood.
HbA1c 8.1 % (reference range 4.0-5.6)"""
PREAUTH = """SYNTHETIC DEMO DATA
Pre-authorisation approval, cashless
Patient Name: Asha Verma
UHID: DH-204511
Approved amount 20,000.00"""
OTHER = """SYNTHETIC DEMO DATA
Discharge Summary
Patient Name: Ravi Kumar
UHID: DH-998877
Date of Admission: 11/11/2026
Hospital course: dengue fever."""


def _zip(files: dict[str, bytes], encrypted: set[str] = frozenset()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(zipfile.ZipInfo(name), data)
    out = bytearray(buf.getvalue())
    for name in encrypted:            # mark the entry as encrypted in its central directory record, as a real one is
        at = out.find(b"PK\x01\x02")
        while at != -1:
            n = int.from_bytes(out[at + 28:at + 30], "little")
            if bytes(out[at + 46:at + 46 + n]) == name.encode():
                out[at + 8] |= 0x1
            at = out.find(b"PK\x01\x02", at + 4)
    return bytes(out)


def _xlsx(rows: list[list]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Bill"
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "ws", lambda *a, **k: SimpleNamespace(root=tmp_path))
    return TestClient(api.app)


def _post(c, data, name="asha.zip"):
    return c.post("/ingest/bundle", content=data, headers={"x-file-name": name})


# --------------------------------------------------------------------------- unpacking
def test_unpack_skips_clutter_nested_encrypted_and_flattens_names():
    data = _zip({"visit/discharge.txt": b"a", "../../escape.txt": b"b", "__MACOSX/visit/._discharge.txt": b"x",
                 ".DS_Store": b"x", "inner.zip": b"PK", "locked.pdf": b"%PDF-1.4", "other/discharge.txt": b"c"},
                encrypted={"locked.pdf"})
    files, skipped = unpack(data)
    assert [n for n, _ in files] == ["discharge.txt", "escape.txt", "discharge (2).txt"]
    why = {s["name"]: s["why"] for s in skipped}
    assert "zip inside the zip" in why["inner.zip"] and "encrypted" in why["locked.pdf"]


def test_unpack_refuses_bad_and_oversized_bundles(monkeypatch):
    with pytest.raises(BundleError, match="not a zip"):
        unpack(b"hello")
    with pytest.raises(BundleError, match="damaged"):
        unpack(b"PK\x03\x04" + b"\x00" * 50)
    monkeypatch.setattr(bundle, "MAX_FILES", 2)
    with pytest.raises(BundleError, match="up to 2"):
        unpack(_zip({"a.txt": b"a", "b.txt": b"b", "c.txt": b"c"}))
    monkeypatch.setattr(bundle, "MAX_FILES", 80)
    monkeypatch.setattr(bundle, "MAX_UNPACKED", 10)
    with pytest.raises(BundleError, match="unpacks to more"):
        unpack(_zip({"a.txt": b"x" * 11}))


def test_unpack_reads_no_more_than_the_limit(monkeypatch):
    monkeypatch.setattr(bundle, "MAX_BYTES", 5)
    files, skipped = unpack(_zip({"big.txt": b"x" * 6, "ok.txt": b"x" * 5}))
    assert [n for n, _ in files] == ["ok.txt"] and skipped[0]["name"] == "big.txt"


# --------------------------------------------------------------------------- identity and dates
def test_bundle_identity_follows_the_majority_and_ignores_a_stray_file():
    a = {"name": "Asha Verma", "name_key": "asha verma", "hospital_id": "DH-1", "abha": None, "admission": "2026-11-11"}
    b = {"name": None, "name_key": None, "hospital_id": "DH-1", "abha": None, "admission": None}
    stray = {"name": "Ravi Kumar", "name_key": "ravi kumar", "hospital_id": "DH-9", "abha": None, "admission": None}
    p = bundle_identity([a, b, stray, a])
    assert p["hospital_id"] == "DH-1" and p["name"] == "Asha Verma"
    assert differs(stray, p) and not differs(b, p) and not differs(a, p)
    assert differs({"name": "Ravi", "name_key": "ravi", "hospital_id": None, "abha": None}, p)
    assert bundle_identity([{"name": None, "name_key": None, "hospital_id": None, "abha": None}])["name"] is None


def test_dates_are_read_day_first():
    assert parse_date("03/04/2026").isoformat() == "2026-04-03"
    assert parse_date("3 Apr 2026").isoformat() == "2026-04-03"
    assert parse_date("31/02/2026") is None and parse_date("soon") is None


# --------------------------------------------------------------------------- end to end
def test_a_complete_bundle_lands_in_one_case_and_reads_ready_or_check(client):
    r = _post(client, _zip({"discharge.txt": DISCHARGE.encode(), "bill.txt": BILL.encode(), "lab.txt": LAB.encode(),
                            "preauth.txt": PREAUTH.encode()}))
    assert r.status_code == 200, r.text
    j = r.json()
    assert {f["case_id"] for f in j["files"]} == {j["case_id"]}           # the lab report names nobody: same case
    lab = next(f for f in j["files"] if f["name"] == "lab.txt")
    assert lab["no_identity"] and lab["how"] == "same patient bundle"
    rep = j["report"]
    assert rep["missing"] == [] and rep["admission"] == "2026-11-11" and rep["discharge"] == "2026-11-14"
    assert rep["status"] in ("ready", "check")
    assert not rep["needs_fixing"]
    case = client.get(f"/ingest/cases/{j['case_id']}").json()
    assert len(case["documents"]) == 4 and case["hospital_id"] == "DH-204511"


def test_problems_are_reported(client):
    bad_bill = BILL.replace("Grand Total 15,500.00", "Grand Total 19,000.00")
    early = DISCHARGE.replace("Date of Discharge: 14/11/2026", "Date of Discharge: 09/11/2026")
    r = _post(client, _zip({"discharge.txt": early.encode(), "bill.txt": bad_bill.encode(), "ravi.txt": OTHER.encode(),
                            "photo.gif": b"GIF89a\x00\x00", "nested.zip": b"PK"}))
    j = r.json()
    rep = j["report"]
    issues = " | ".join(i["issue"] for i in rep["needs_fixing"] + rep["check"])
    assert rep["status"] == "needs_fixing"
    assert "another patient" in issues and "DH-998877" in issues                       # Ravi's file
    assert "before admission" in issues                                                # discharge before admission
    assert "bill: Lines add up to 15,500.00" in issues                                 # arithmetic
    assert "not read" in issues and "nested.zip" in [s["name"] for s in j["skipped"]]
    ravi = next(f for f in j["files"] if f["name"] == "ravi.txt")
    assert ravi["case_id"] != j["case_id"]                                             # never merged into Asha's case


def test_missing_documents_and_duplicates(client):
    first = _post(client, _zip({"bill.txt": BILL.encode()})).json()
    assert "missing: discharge summary" in [i["issue"] for i in first["report"]["needs_fixing"]]
    again = _post(client, _zip({"bill.txt": BILL.encode(), "discharge.txt": DISCHARGE.encode()})).json()
    dup = next(f for f in again["files"] if f["name"] == "bill.txt")
    assert dup["duplicate"]
    assert any("already filed" in i["issue"] for i in again["report"]["check"])


def test_an_excel_bill_is_read_and_checked(client):
    xl = _xlsx([["SYNTHETIC DEMO DATA"], ["Final bill"], ["Patient Name: Asha Verma"], ["UHID: DH-204511"],
                ["Room Rent (3 days)", 13500], ["Pharmacy", 2000], ["Grand Total", 15500]])
    j = _post(client, _zip({"bill.xlsx": xl, "discharge.txt": DISCHARGE.encode()})).json()
    bill = next(f for f in j["files"] if f["name"] == "bill.xlsx")
    assert bill["type"] == "invoice" and bill["case_id"] == j["case_id"]
    assert not [i for i in j["report"]["check"] if i["file"] == "bill.xlsx" and i["issue"].startswith("bill:")]


def test_old_excel_and_plain_zips_are_explained(client):
    old = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100
    j = _post(client, _zip({"bill.xls": old, "discharge.txt": DISCHARGE.encode()})).json()
    refused = next(f for f in j["files"] if f["name"] == "bill.xls")
    assert "Save it as .xlsx" in refused["refused"]
    # A zip sent to the single-document upload points to the bundle upload.
    one = client.post("/ingest/document", content=_zip({"a.txt": b"x"}), headers={"x-file-name": "a.zip"})
    assert one.status_code == 422 and "patient bundle" in one.json()["detail"]
    assert _post(client, b"not a zip").status_code == 422


def test_a_hospital_id_typed_without_its_hyphen_is_the_same_patient(client):
    lab = LAB.replace("Lab report", "Lab report\nName : ASHA VERMA\nUHID : DH204511")
    j = _post(client, _zip({"discharge.txt": DISCHARGE.encode(), "lab.txt": lab.encode()})).json()
    assert {f["case_id"] for f in j["files"]} == {j["case_id"]}
    assert not any("another patient" in i["issue"] for i in j["report"]["needs_fixing"])
    assert differs({"hospital_id": "dh/204511"}, {"hospital_id": "DH-204511"}) is None


def test_bill_total_is_the_gross_and_a_breakdown_sheet_is_not_counted_twice():
    from codingict.bill import parse_bill
    text = ("Sheet: Final Bill\nRoom Rent | 4 | 4500 | 18000\nPharmacy - see sheet 2 | 1 | 3000 | 3000\n"
            "Grand Total | | | 23000\nAdvance paid | | | 10000\nNet payable | | | 13000\n"
            "Sheet: Pharmacy\nInj. Ceftriaxone | 8 | 1440\nIV fluids | 12 | 1560")
    b = parse_bill(text)
    assert b["bill_total"] == 23000 and b["line_total"] == 21000
    assert any("Lines add up to 21,000.00" in f and "23,000.00" in f for f in b["checks"]["findings"])
    assert parse_bill("Room Rent 500\nNet payable 500")["bill_total"] == 500       # no gross stated: net is the total


# --------------------------------------------------------------------------- room rent and approved amount
from codingict.ingest.bundle import approved_amount, room_limit, room_rent  # noqa: E402

PREAUTH_LIMIT = """SYNTHETIC DEMO DATA
Pre-authorisation approval, cashless
Patient Name: Asha Verma
UHID: DH-204511
Approved amount: 12,000.00
Enhancement requested: 3,500.00 (pending)
Room category approved: Semi Private, room rent limit 4,000 per day"""


def test_room_limit_and_approved_amount_are_read():
    assert room_limit(["Room rent limit 4,000 per day"]) == 4000
    assert room_limit(["Eligible room rent: Rs. 5000/day"]) == 5000
    assert room_limit(["Room rent capped at 1% of sum insured"]) is None          # a share is not worked out
    assert room_limit(["Room rent (3 days) 13,500.00"]) is None                    # a bill line is not a limit
    assert approved_amount(["Authorised amount: 60,000.00"]) == 60000


def test_room_rent_per_day_from_columns_days_or_stay():
    cols = [{"description": "Room Rent - Semi Private (4 days) | 4 | 4500", "amount": 18000, "category": "room"},
            {"description": "ICU Charges (1 day) | 1 | 12000", "amount": 12000, "category": "room"}]
    assert room_rent(cols, 4) == {"per_day": 4500, "days": 4, "line": "Room Rent - Semi Private (4 days)"}
    assert room_rent([{"description": "Room Rent (3 days)", "amount": 13500}], None)["per_day"] == 4500
    assert room_rent([{"description": "Bed charges", "amount": 9000}], 2)["per_day"] == 4500
    assert room_rent([{"description": "ICU charges", "amount": 9000}], 2) is None


def test_bundle_flags_room_rent_over_limit_and_bill_over_approved(client):
    j = _post(client, _zip({"discharge.txt": DISCHARGE.encode(), "bill.txt": BILL.encode(),
                            "preauth.txt": PREAUTH_LIMIT.encode()})).json()
    rep = j["report"]
    kinds = {m["kind"]: m for m in rep["money"]}
    room = kinds["room_rent"]
    assert (room["limit"], room["billed_per_day"], room["days"], room["excess"]) == (4000, 4500, 3, 1500)
    over = kinds["over_approved"]
    assert (over["approved"], over["bill_total"], over["gap"], over["enhancement_pending"]) == (12000, 15500, 3500, True)
    text = " | ".join(i["issue"] for i in rep["check"])
    assert "above the pre-authorised limit of 4,000" in text and "enhancement is pending" in text


def test_no_money_flags_within_limits(client):
    ok = PREAUTH_LIMIT.replace("4,000 per day", "5,000 per day").replace("12,000.00", "20,000.00")
    j = _post(client, _zip({"discharge.txt": DISCHARGE.encode(), "bill.txt": BILL.encode(), "preauth.txt": ok.encode()})).json()
    assert j["report"]["money"] == []
