from fastapi.testclient import TestClient

from codingict.ingest.assemble import Cases, identity, split

NOTE = """SYNTHETIC DEMO DATA
Demo Hospital (fictional)
Patient Name: Asha Verma   Age: 52 F
UHID: DH-204511
Date of Admission: 11/11/2026
Progress note: type 2 diabetes, hypertension."""
BILL = """SYNTHETIC DEMO DATA
Final bill
Patient Name: Mrs. Asha Verma
UHID: DH-204511
Date of Admission: 11/11/2026
Room Rent (3 days) 13,500.00
Grand Total 13,500.00"""
LAB = """SYNTHETIC DEMO DATA
Lab report
Name: Asha Verma
Visit date: 12/11/2026
HbA1c 8.1 %"""
OTHER = """SYNTHETIC DEMO DATA
Patient Name: Ravi Kumar
UHID: DH-998877
Date of Admission: 11/11/2026
Discharge summary: dengue fever."""


def test_identity_fields():
    i = identity(NOTE)
    assert i["name"] == "Asha Verma" and i["hospital_id"] == "DH-204511" and i["admission"] == "2026-11-11"
    assert identity("ABHA: 91-1234-5678-9012\nPatient Name: X Y")["abha"] == "91-1234-5678-9012"


def test_documents_of_one_visit_share_a_case(tmp_path):
    c = Cases(tmp_path / "cases.sqlite")
    a = c.attach({"sha256": "a" * 64, "filename": "note.txt", "type": "clinical_note"}, identity(NOTE))
    b = c.attach({"sha256": "b" * 64, "filename": "bill.txt", "type": "invoice"}, identity(BILL))
    l = c.attach({"sha256": "c" * 64, "filename": "lab.txt", "type": "lab"}, identity(LAB))
    assert a["new"] and b["case"]["id"] == a["case"]["id"] and b["how"] == "hospital ID"
    assert not b["conflict"]                                              # "Mrs. Asha Verma" is the same name
    assert l["case"]["id"] == a["case"]["id"] and l["how"] == "name and admission date"
    o = c.attach({"sha256": "d" * 64, "filename": "other.txt", "type": "discharge_summary"}, identity(OTHER))
    assert o["new"] and o["case"]["id"] != a["case"]["id"]
    d = c.attach({"sha256": "b" * 64, "filename": "bill-again.txt", "type": "invoice"}, identity(BILL))
    assert d["duplicate"]
    assert len(c.get(a["case"]["id"])["documents"]) == 3


def test_id_with_a_different_name_is_flagged_and_no_identity_opens_a_flagged_case(tmp_path):
    c = Cases(tmp_path / "cases.sqlite")
    c.attach({"sha256": "a" * 64, "filename": "note.txt", "type": "x"}, identity(NOTE))
    r = c.attach({"sha256": "e" * 64, "filename": "wrong.txt", "type": "x"}, identity(NOTE.replace("Asha Verma", "Sunil Rao")))
    assert r["conflict"] and r["case"]["flags"]
    n = c.attach({"sha256": "f" * 64, "filename": "blank.txt", "type": "x"}, identity("SYNTHETIC page with no names"))
    assert n["new"] and n["case"]["flags"]
    moved = c.move(n["case"]["id"], "f" * 64, r["case"]["id"])
    assert any(d["matched_by"] == "moved by a person" for d in moved["documents"])


def test_split_multi_patient_scan():
    segs = split([NOTE, "continued: plan reviewed", OTHER, LAB])
    assert [s["pages"] for s in segs] == [[1, 2], [3], [4]]
    assert segs[0]["identity"]["hospital_id"] == "DH-204511" and segs[1]["identity"]["hospital_id"] == "DH-998877"


def test_api_assembles_uploads(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from codingict import api
    monkeypatch.setattr(api, "ws", lambda *a, **k: SimpleNamespace(root=tmp_path))
    cl = TestClient(api.app)
    r1 = cl.post("/ingest/document?filename=note.txt&assemble=true", content=NOTE.encode()).json()
    r2 = cl.post("/ingest/document?filename=bill.txt&assemble=true", content=BILL.encode()).json()
    assert r1["assembly"]["segments"][0]["case_id"] == r2["assembly"]["segments"][0]["case_id"]
    r3 = cl.post("/ingest/document?filename=bill.txt&assemble=true", content=BILL.encode()).json()
    assert r3["assembly"]["segments"][0]["duplicate"] and r3["route"] == "human_review"
    cases = cl.get("/ingest/cases").json()
    assert any(c["documents"] == 2 for c in cases)


def test_an_upload_names_its_file_in_a_header_so_the_name_is_in_no_address(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from codingict import api, intake
    monkeypatch.setattr(api, "ws", lambda *a, **k: SimpleNamespace(root=tmp_path))
    cl = TestClient(api.app)
    hindi = "C%3A%5Cward%203%5C%E0%A4%A8%E0%A5%8B%E0%A4%9F.txt"                 # a path, a space and a Hindi name
    r = cl.post("/ingest/document?assemble=true", content=NOTE.encode(), headers={"x-file-name": hindi})
    case = r.json()["assembly"]["segments"][0]["case_id"]
    assert cl.get(f"/ingest/cases/{case}").json()["documents"][0]["filename"] == "\u0928\u094b\u091f.txt"
    # The header is the name. A name in the address is still read when there is no header, for callers that send it there.
    assert cl.post("/ingest/document?filename=old.pdf", content=BILL.encode(), headers={"x-file-name": "bill.txt"}).status_code == 200
    assert cl.post("/ingest/document?filename=lab.pdf", content=LAB.encode()).status_code == 422
    # Wherever it came from, the name is held to the content and to a length.
    wrong = cl.post("/ingest/document", content=LAB.encode(), headers={"x-file-name": "lab.pdf"})
    assert wrong.status_code == 422 and "file name says .pdf" in wrong.json()["detail"]
    long = cl.post("/ingest/document", content=LAB.encode(), headers={"x-file-name": "n" * (intake.NAME_MAX + 1)})
    assert long.status_code == 422 and "longer than 200 characters" in long.json()["detail"]
    # The reading-only endpoints take the name the same way.
    assert cl.post("/intake/document", content=NOTE.encode(), headers={"x-file-name": "note.txt"}).status_code == 200
    rows = cl.post("/intake/document", content=b"note,id\nstable,1\n", headers={"x-file-name": "rows.csv"})
    assert rows.status_code == 422 and "CSV" in rows.json()["detail"]             # only the name says it is a CSV
    sas = cl.post("/intake/sas", content=b"data x; run;", headers={"x-file-name": "program.sas"})
    assert sas.status_code == 422 and "SAS program" in sas.json()["detail"]
    assert intake.upload_name(None, "a%20b.txt") == "a%20b.txt"                    # a name from the address is not decoded twice
    assert intake.upload_name("a%20b.txt", "ignored.txt") == "a b.txt" and intake.upload_name(None, "") == ""
