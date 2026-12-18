"""Scans and files from another system (POST /inbound/files), with the same key that sends documents.

A file goes through the checks, the reading and the filing that an upload on the Cases page goes through. It is filed
once, in its patient's case, in the key's own workspace; the reply and the record carry no text; a file that fails a
check leaves nothing behind; a document sent as a file is pointed to the other address; and what the server could
not read this time is read again when it is sent again.
"""
from __future__ import annotations

import csv
import hashlib
import io
from pathlib import Path

import pytest
from codingict import api, inbound_api, ingest, intake, integrations, interop_api
from codingict.integrations import Integrations
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
HL7 = (Path(__file__).parent / "interop_samples" / "mdm_t02.hl7").read_bytes()
REFUSED = {"detail": "missing or invalid integration key"}
PROCESS = ingest.process

WHO = "SYNTHETIC DEMO DATA\nDemo Hospital (fictional)\nPatient Name: Asha Verma   Age: 52 F\nUHID: DH-204511\nDate of Admission: 11/11/2026\n"
NOTE = (WHO + next(csv.DictReader(io.StringIO((ROOT / "data" / "demo" / "notes.csv").read_text())))["note"]).encode()
BILL = b"""SYNTHETIC DEMO DATA
Final bill
Patient Name: Mrs. Asha Verma
UHID: DH-204511
Date of Admission: 11/11/2026
Room Rent (3 days) 13,500.00
Consultation fees 2,500.00
Pharmacy 8,750.00
Grand Total 24,750.00"""
OTHER = b"""SYNTHETIC DEMO DATA
Discharge summary
Patient Name: Ravi Kumar
UHID: DH-998877
Date of Admission: 11/11/2026
Hospital course: dengue fever, uneventful. Condition at discharge: stable. Date of discharge: 15/11/2026"""
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 64


def _coded(doc, flow_id, actor):
    """Stands in for the coding flow at the documents address: these tests are about files."""
    _coded.calls.append((doc.source_format, actor))
    return {"status": "coded", "payer": None, "payer_record": None, "notes": [],
            "encounter": {"encounter_id": f"enc-{len(_coded.calls):04d}", "status": "pending_review",
                          "result": {"codes": [{"code": "I10"}], "em": {"code": "99213"}}}}


@pytest.fixture
def door(tmp_path, monkeypatch):
    """A single-workspace server with no sign-in (local development), reading with the basic engine whatever other
    reader this machine happens to have."""
    for name in ("MULTI_TENANT", "BACKEND_TOKEN", "INBOUND_PER_MINUTE", "CODINGICT_MALWARE_SCANNER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CODINGICT_OCR_DEFAULT", "basic")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(interop_api, "code_document", _coded)
    _coded.calls = []
    (tmp_path / "models").mkdir()
    api.ws.cache_clear(); integrations.store_for.cache_clear(); inbound_api._HITS.clear()
    yield TestClient(api.app)
    api.ws.cache_clear(); integrations.store_for.cache_clear(); inbound_api._HITS.clear()


def _key(c: TestClient, name: str = "Sunrise HIS (Mirth)", **kw) -> dict:
    r = c.post("/connections/keys", json={"name": name}, **kw)
    assert r.status_code == 200, r.text
    return r.json()


def _file(c: TestClient, key: str | None, body: bytes = NOTE, name: str | None = "note.txt", **headers):
    h = {**({"x-integration-key": key} if key else {}), **({"x-file-name": name} if name is not None else {}), **headers}
    return c.post("/inbound/files", content=body, headers=h)


def _document(c: TestClient, key: str, body: bytes = HL7):
    return c.post("/inbound/documents", content=body, headers={"x-integration-key": key})


def _log(c: TestClient, **kw) -> list[dict]:
    return c.get("/connections/received", **kw).json()["messages"]


def _stored(root: Path) -> list[Path]:
    return [p for p in (root / "originals").rglob("*") if p.is_file()] if (root / "originals").exists() else []


# --------------------------------------------------------------------------- the door
def test_the_file_address_stays_shut_without_a_key_that_this_workspace_made(door, tmp_path):
    made = _key(door)
    workspace, kid, secret = integrations.parse(made["key"])
    for bad in (None, "", "Bearer " + made["key"], "not-a-key", f"cik_{workspace}_{kid}_{'0' * 48}",
                f"cik_{workspace}_{'0' * 12}_{secret}", f"cik_acme-com_{kid}_{secret}"):
        r = _file(door, bad)
        assert r.status_code == 401 and r.json() == REFUSED, bad            # one answer, whatever was wrong
    assert _log(door) == [] and _stored(tmp_path) == [] and door.get("/ingest/cases").json() == []
    door.post(f"/connections/keys/{made['id']}/revoke")
    assert _file(door, made["key"]).status_code == 401 and _stored(tmp_path) == []      # a revoked key stops at once


def test_a_file_is_checked_read_filed_and_recorded_without_its_text(door, tmp_path):
    made = _key(door)
    r = _file(door, made["key"], NOTE, "C%3A%5Cscans%5Copd%20note.txt")       # a path and spaces, percent-encoded
    j = r.json()
    sha = hashlib.sha256(NOTE).hexdigest()
    assert r.status_code == 200 and j["status"] == "filed" and j["id"].startswith("in-")
    assert j["format"] == "txt" and j["document_type"] == "clinical_note" and j["source_ref"] == "opd note.txt"
    assert j["file"] == {"sha256": sha, "bytes": len(NOTE), "malware_scan": "not_scanned"} and j["pages"] == 1
    assert j["reasons"] == ["no malware scanner configured"]                  # said, not hidden; it does not stop filing
    (case,) = j["cases"]
    assert case == {"case_id": case["case_id"], "pages": [1], "matched_by": "new case", "new": True, "duplicate": False}
    assert set(j) == {"id", "status", "format", "document_type", "source_ref", "file", "pages", "cases", "reasons"}
    assert "Asha" not in r.text and "DH-204511" not in r.text and "text" not in j and "record" not in j      # no text, no patient

    # It is where an upload on the Cases page would be: the original kept as it came, the reading, the case.
    assert [p.read_bytes() for p in _stored(tmp_path)] == [NOTE]
    filed = door.get(f"/ingest/cases/{case['case_id']}").json()
    assert filed["patient"] == "Asha Verma" and filed["hospital_id"] == "DH-204511" and len(filed["documents"]) == 1
    doc = filed["documents"][0]
    assert doc["sha256"] == sha and doc["filename"] == "opd note.txt" and doc["sender"] == "system:Sunrise HIS (Mirth)"
    reading = door.get(f"/ingest/extractions/{sha}").json()
    assert reading["versions"][0]["actor"] == "system:Sunrise HIS (Mirth)" and reading["current"]["filename"] == "opd note.txt"

    # The record of what the system sent: what it was and where it went, and nothing of what it said.
    log = door.get("/connections/received").json()
    (row,) = log["messages"]
    assert row["id"] == j["id"] and row["source"] == "Sunrise HIS (Mirth)" and row["key_id"] == made["id"]
    assert row["status"] == "filed" and row["format"] == "txt" and row["document_type"] == "clinical_note"
    assert row["bytes"] == len(NOTE) and row["sha256"] == sha and row["source_ref"] == "opd note.txt"
    assert row["cases"] == [case["case_id"]] and row["encounter_id"] is None and "reply" not in row and row["reason"] is None
    assert "Asha" not in str(log) and "DH-204511" not in str(log) and log["messages_total"] == 1
    assert door.get("/connections/keys").json()["keys"][0]["uses"] == 1 and _coded.calls == []       # filed, not coded


def test_the_same_file_sent_twice_is_filed_once(door, tmp_path):
    first, other = _key(door), _key(door, "Lakeview EMR")
    a = _file(door, first["key"]).json()
    b = _file(door, first["key"], NOTE, "another-name.txt")                    # the bytes decide, not the name
    assert b.status_code == 200 and b.json() == {**a, "duplicate": True}
    case = a["cases"][0]["case_id"]
    assert len(door.get(f"/ingest/cases/{case}").json()["documents"]) == 1 and len(_log(door)) == 1 and len(_stored(tmp_path)) == 1
    assert door.get("/connections/keys").json()["keys"][1]["uses"] == 1         # the repeat is not counted again

    c = _file(door, other["key"]).json()           # another system sending the same file: its own message, the same case
    assert c["id"] != a["id"] and "duplicate" not in c and c["status"] == "route_to_person"
    assert c["cases"] == [{"case_id": case, "pages": [1], "matched_by": "same file", "new": False, "duplicate": True}]
    assert any("already in case" in x for x in c["reasons"])
    assert len(door.get(f"/ingest/cases/{case}").json()["documents"]) == 1 and len(_stored(tmp_path)) == 1

    d = _file(door, first["key"], NOTE + b"\nAddendum: reviewed.").json()       # a changed file is a new message
    assert d["id"] not in (a["id"], c["id"]) and d["cases"][0]["case_id"] == case and len(_stored(tmp_path)) == 2


def test_files_of_one_visit_share_a_case_and_a_file_with_two_patients_is_split(door):
    key = _key(door)["key"]
    note, bill = _file(door, key, NOTE, "note.txt").json(), _file(door, key, BILL, "bill.txt").json()
    assert bill["document_type"] == "invoice" and bill["cases"][0]["case_id"] == note["cases"][0]["case_id"]
    assert bill["cases"][0]["matched_by"] == "hospital ID" and bill["cases"][0]["new"] is False and bill["status"] == "filed"
    both = _file(door, key, NOTE + b"\f" + OTHER, "ward-batch.txt").json()
    assert both["status"] == "route_to_person" and both["pages"] == 2 and [c["pages"] for c in both["cases"]] == [[1], [2]]
    assert both["cases"][0]["case_id"] == note["cases"][0]["case_id"] and both["cases"][1]["new"] is True
    assert any("2 patients" in x for x in both["reasons"])
    assert sorted(c["documents"] for c in door.get("/ingest/cases").json()) == [1, 3]
    assert _log(door)[0]["cases"] == [c["case_id"] for c in both["cases"]]


def test_a_file_the_reader_is_unsure_about_is_filed_for_a_person_to_check(door):
    key = _key(door)["key"]
    vague = WHO.encode() + b"Patient called. Will follow up next week regarding the forms and the amount."
    j = _file(door, key, vague, "message.txt").json()
    assert j["status"] == "route_to_person" and any("document type unclear" in x for x in j["reasons"])
    assert j["cases"][0]["new"] is True and _log(door)[0]["status"] == "route_to_person"       # filed all the same
    assert _log(door)[0]["reason"].startswith("document type unclear") and "malware" not in _log(door)[0]["reason"]   # the admin sees why
    # A person's own upload into the same case says nothing about a sending system.
    assert door.post("/ingest/document?filename=bill.txt&assemble=true", content=BILL).status_code == 200
    docs = door.get(f"/ingest/cases/{j['cases'][0]['case_id']}").json()["documents"]
    assert [d.get("sender") for d in docs] == ["system:Sunrise HIS (Mirth)", None] and "sender" not in docs[1]


def test_a_word_file_is_read_without_a_scan_engine(door):
    docx = pytest.importorskip("docx")
    buf = io.BytesIO()
    d = docx.Document()
    for line in NOTE.decode().splitlines():
        d.add_paragraph(line)
    d.save(buf)
    j = _file(door, _key(door)["key"], buf.getvalue(), "note.docx").json()
    assert j["format"] == "docx" and j["document_type"] == "clinical_note" and j["cases"][0]["new"] is True, j


def test_a_word_file_that_unpacks_to_far_more_than_it_weighs_is_not_opened(door, tmp_path, monkeypatch):
    """A .docx is a zip. A few hundred kilobytes can declare gigabytes, and opening it reads them all into memory."""
    import zipfile
    docx = pytest.importorskip("docx")
    plain = io.BytesIO()
    docx.Document().save(plain)
    src, heavy = zipfile.ZipFile(io.BytesIO(plain.getvalue())), io.BytesIO()
    with zipfile.ZipFile(heavy, "w", zipfile.ZIP_DEFLATED) as z:
        for item in src.infolist():
            body = src.read(item.filename)
            z.writestr(item.filename, body + b" " * (2 * 1024 * 1024) if item.filename == "word/document.xml" else body)
    assert len(heavy.getvalue()) < 100_000                                  # light to send
    key = _key(door)["key"]
    monkeypatch.setattr(intake, "MAX_BYTES", 1024 * 1024)                   # its text alone: no more than a text file may hold
    r = _file(door, key, heavy.getvalue(), "report.docx")
    assert r.status_code == 422 and r.json()["status"] == "rejected" and "text of this Word file is larger than 1 MB" in r.json()["reason"]
    monkeypatch.setattr(intake, "MAX_BYTES", 12 * 1024 * 1024)
    monkeypatch.setattr(intake, "MAX_DOCX_UNPACKED", 1024 * 1024)           # everything in it together
    r = _file(door, key, heavy.getvalue(), "report.docx")
    assert r.status_code == 422 and r.json()["status"] == "rejected" and "unpacks to more than 1 MB" in r.json()["reason"]
    person = door.post("/ingest/document?filename=report.docx", content=heavy.getvalue())
    assert person.status_code == 422 and "unpacks to more than 1 MB" in person.json()["detail"]        # the same for a person
    assert _stored(tmp_path) == []
    assert _file(door, key, plain.getvalue(), "empty.docx").status_code == 200                           # an ordinary one is read


# --------------------------------------------------------------------------- what is refused
def test_a_file_that_fails_a_check_is_refused_and_leaves_nothing_behind(door, tmp_path):
    key = _key(door)["key"]
    bad = [(b"hello note EICAR-STANDARD-ANTIVIRUS-TEST-FILE", "n.txt", "malware scan flagged"),
           (PNG, "scan.pdf", "file name says .pdf but the content is PNG"),
           (NOTE, "note.pdf", "file name says .pdf but the content is plain text"),
           (b"MZ\x90\x00\x03\x00binary", "x.exe", "not supported"),
           (b"PK\x03\x04notreallyzip", "a.docx", "zip archive")]
    for body, name, why in bad:
        r = _file(door, key, body, name)
        assert r.status_code == 422 and r.json()["status"] == "rejected" and why in r.json()["reason"], (name, r.text)
        assert set(r.json()) == {"id", "status", "reason", "source_ref"} and r.json()["source_ref"] == name
    assert _stored(tmp_path) == [] and door.get("/ingest/cases").json() == []
    assert [m["status"] for m in _log(door)] == ["rejected"] * len(bad) and all(m["cases"] == [] for m in _log(door))
    assert [m["source_ref"] for m in _log(door)] == [name for _, name, _ in reversed(bad)]     # which file it was, for the admin

    # Never recorded at all: nothing to read, too large to take, a name too long to keep.
    for r, code in ((_file(door, key, b"  \r\n"), 422), (_file(door, key, b"x" * (intake.MAX_BYTES + 1)), 413),
                    (_file(door, key, NOTE, "n" * 197 + ".txt"), 422)):
        assert r.status_code == code and "detail" in r.json(), r.text
    assert len(_log(door)) == len(bad) and _stored(tmp_path) == []
    assert _file(door, key, NOTE, "n" * 196 + ".txt").status_code == 200           # 200 characters are kept


def test_what_was_refused_is_read_again_when_it_is_sent_again(door):
    key = _key(door)["key"]
    first = _file(door, key, NOTE, "note.pdf")                                  # the name was wrong, not the file
    again = _file(door, key, NOTE, "note.pdf")
    assert first.status_code == again.status_code == 422 and again.json() == first.json() and "duplicate" not in again.json()
    fixed = _file(door, key, NOTE, "note.txt")
    assert fixed.status_code == 200 and fixed.json()["status"] == "filed" and fixed.json()["id"] == first.json()["id"]
    assert len(_log(door)) == 1 and _log(door)[0]["status"] == "filed" and _log(door)[0]["reason"] is None
    assert door.get("/connections/keys").json()["keys"][0]["uses"] == 1


def test_a_document_sent_as_a_file_is_pointed_to_the_other_address_and_can_go_there(door, tmp_path):
    key = _key(door)["key"]
    wrong = _file(door, key, HL7, "note.hl7")
    assert wrong.status_code == 422 and wrong.json()["reason"] == "this is an HL7 v2 message, not a file: post it to /inbound/documents"
    assert _file(door, key, b'{"resourceType": "Composition"}', "c.json").json()["reason"].startswith("this is a FHIR resource")
    assert _stored(tmp_path) == [] and door.get("/ingest/cases").json() == [] and _coded.calls == []
    right = _document(door, key)
    assert right.status_code == 200 and right.json()["status"] == "coded" and right.json()["id"] == wrong.json()["id"]
    assert _coded.calls == [("hl7v2", "system:Sunrise HIS (Mirth)")]

    # And the other way: a file sent as a document is told where files go, and is then filed there.
    refused = _document(door, key, NOTE)
    assert refused.status_code == 422 and "post files" not in refused.json()["reason"]         # plain text could be either
    scan = _document(door, key, PNG)
    assert scan.status_code == 422 and scan.json()["reason"].endswith("this is a PNG file: post files to /inbound/files")
    filed = _file(door, key, NOTE)
    assert filed.status_code == 200 and filed.json()["status"] == "filed" and filed.json()["id"] == refused.json()["id"]


def test_bytes_taken_at_one_address_are_not_done_again_at_the_other(door, tmp_path):
    key = _key(door)["key"]
    filed = _file(door, key).json()
    again = _document(door, key, NOTE)
    assert again.status_code == 200 and again.json() == {**filed, "duplicate": True}
    assert _coded.calls == [] and len(_log(door)) == 1 and len(_stored(tmp_path)) == 1


def test_an_erased_document_is_not_brought_back_by_a_system_that_sends_it_again(door, tmp_path):
    first, later = _key(door), _key(door, "Night batch")
    sha = _file(door, first["key"]).json()["file"]["sha256"]
    assert door.post(f"/ingest/extractions/{sha}/erase", json={"reason": "patient request", "confirm": True}).status_code == 200
    assert _stored(tmp_path) == []
    r = _file(door, later["key"])                       # another key, so it is a new message, not a repeat of the first
    assert r.status_code == 422 and r.json()["status"] == "rejected" and "was erased from this workspace on" in r.json()["reason"]
    assert _stored(tmp_path) == [] and door.get(f"/ingest/extractions/{sha}").json()["erased"]


# --------------------------------------------------------------------------- what could not be done this time
def test_a_file_the_server_could_not_read_this_time_is_read_again_when_resent(door, monkeypatch):
    key = _key(door)["key"]

    def busy(*a, **k):
        raise intake.IntakeUnavailable("Reading the scan took too long. Try a smaller or cleaner file.")
    monkeypatch.setattr(ingest, "process", busy)
    r = _file(door, key)
    assert r.status_code == 503 and r.json() == {"id": r.json()["id"], "status": "failed",
                                                "reason": "Reading the scan took too long. Try a smaller or cleaner file."}
    assert _log(door)[0]["status"] == "failed" and "took too long" in _log(door)[0]["reason"]

    def boom(*a, **k):
        raise RuntimeError("Asha Verma: a detail that must not reach the sender or the record")
    monkeypatch.setattr(ingest, "process", boom)
    r2 = _file(door, key)
    assert r2.status_code == 500 and r2.json()["id"] == r.json()["id"] and "Asha" not in r2.text
    assert r2.json()["reason"] == "the file could not be read right now; send it again later"
    assert _log(door)[0]["reason"] == "unexpected error (RuntimeError)"

    monkeypatch.setattr(ingest, "process", PROCESS)
    ok = _file(door, key)
    assert ok.status_code == 200 and ok.json()["status"] == "filed" and ok.json()["id"] == r.json()["id"] and "duplicate" not in ok.json()
    assert len(_log(door)) == 1 and _log(door)[0]["status"] == "filed" and _log(door)[0]["reason"] is None


def test_no_scan_engine_is_the_servers_fault_not_the_files(door, monkeypatch):
    """A person is told the same sentence as before (422). A system is told to send it again (503), so its file is
    not written off as unreadable on a server that only lacked its reader that day."""
    from codingict.ingest import layout, pipeline
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (60, 40), "white").save(buf, "PNG")
    monkeypatch.setattr(pipeline, "default_engine", layout.BasicEngine)      # what a server without Tesseract uses
    monkeypatch.setattr(intake, "ocr_available", lambda: False)
    assert issubclass(intake.IntakeUnavailable, intake.IntakeError)
    person = door.post("/ingest/document?filename=scan.png", content=buf.getvalue())
    assert person.status_code == 422 and "OCR engine, which is not installed" in person.json()["detail"]
    system = _file(door, _key(door)["key"], buf.getvalue(), "scan.png")
    assert system.status_code == 503 and system.json()["status"] == "failed" and "OCR engine, which is not installed" in system.json()["reason"]


def test_running_out_of_time_or_lacking_a_tool_is_not_blamed_on_the_file(tmp_path, monkeypatch):
    """The three places where the reader gives up for the server's own reasons. Each must say so, or a system's file
    is refused for good (422) when sending it again later would have worked."""
    import subprocess

    def slow(*a, **k):
        raise subprocess.TimeoutExpired(cmd="tesseract", timeout=120)
    monkeypatch.setattr(intake.subprocess, "run", slow)
    with pytest.raises(intake.IntakeUnavailable, match="took too long"):
        intake._tesseract(tmp_path / "page.png")
    monkeypatch.setattr(intake.shutil, "which", lambda name: None)
    with pytest.raises(intake.IntakeUnavailable, match="poppler"):
        intake._render_pdf_pages(b"%PDF-1.4", [1])
    with pytest.raises(intake.IntakeUnavailable, match="OCR engine"):
        intake.extract_document(PNG, "scan.png")
    with pytest.raises(intake.IntakeError) as damaged:            # a damaged file is still the file's fault
        intake.extract_document(b"%PDF-1.4 not a real pdf", "x.pdf")
    assert not isinstance(damaged.value, intake.IntakeUnavailable)


def test_a_sender_still_at_work_is_asked_to_wait(door):
    key = _key(door)["key"]
    s = inbound_api.store()
    s.begin(s.check(*integrations.parse(key)[1:]), NOTE)          # the first copy is still being worked on
    r = _file(door, key)
    assert r.status_code == 409 and r.headers["retry-after"] == "30" and door.get("/ingest/cases").json() == []


def test_a_refusal_being_looked_at_again_is_not_handed_out_as_the_answer(tmp_path):
    s = Integrations(tmp_path)
    key = s.check(*integrations.parse(s.create("Sunrise HIS", "admin@x.test", now=1000.0)["key"])[1:])
    row, mine = s.begin(key, b"%PDF-1.4 x", now=2000.0)
    s.finish(row["id"], "rejected", {"id": row["id"], "status": "rejected", "reason": "first answer"})
    again, mine = s.begin(key, b"%PDF-1.4 x", now=2001.0)
    assert mine and again["id"] == row["id"] and again["status"] == "received" and again["reply"] is None
    third, mine = s.begin(key, b"%PDF-1.4 x", now=2002.0)         # a copy arriving meanwhile waits; it gets no old answer
    assert not mine and third["reply"] is None
    s.finish(row["id"], "filed", {"id": row["id"], "status": "filed", "cases": [{"case_id": "case-1"}]})
    done, mine = s.begin(key, b"%PDF-1.4 x", now=2003.0)
    assert not mine and done["reply"]["status"] == "filed" and s.received()[0]["cases"] == ["case-1"]
    assert s.summary(now=2003.0)["messages_total"] == 1


def test_files_and_documents_share_one_pace_limit(door, monkeypatch):
    monkeypatch.setenv("INBOUND_PER_MINUTE", "3")
    key = _key(door)["key"]
    codes = [_file(door, key, NOTE + str(i).encode()).status_code for i in range(2)] + [_document(door, key).status_code]
    assert codes == [200, 200, 200]
    r = _file(door, key, NOTE + b"one too many")
    assert r.status_code == 429 and 1 <= int(r.headers["retry-after"]) <= 60 and len(_log(door)) == 3


# --------------------------------------------------------------------------- with sign-in on, and one workspace per key
def test_a_key_files_through_the_web_service_only_and_opens_no_upload_path_for_people(door, monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "tok")
    monkeypatch.setenv("ADMIN_EMAILS", "admin@x.test")
    api.users.cache_clear()
    try:
        web = {"x-backend-token": "tok"}
        admin = {**web, "x-user-email": "admin@x.test"}
        assert door.post("/auth/users/login", json={"email": "admin@x.test", "email_verified": True}, headers=web).status_code == 200
        key = _key(door, headers=admin)["key"]
        assert _file(door, key).status_code == 401                               # not through the web service: no way in
        assert _file(door, key, **web).json()["status"] == "filed"               # as the web service passes it on: no person
        for path in ("/ingest/document", "/ingest/document?assemble=true"):      # a key is not a person
            assert door.post(path, content=BILL, headers={**web, "x-integration-key": key}).status_code == 403, path
        assert door.get("/ingest/cases", headers={**web, "x-integration-key": key}).status_code == 403
        assert len(door.get("/ingest/cases", headers=admin).json()) == 1
    finally:
        api.users.cache_clear()


def test_a_file_lands_in_the_workspace_of_its_key_and_nowhere_else(door, tmp_path, monkeypatch):
    monkeypatch.setenv("MULTI_TENANT", "1")
    monkeypatch.setattr(api, "DEFAULT_MODEL", "test")
    api.ws.cache_clear()
    alpha, beta = {"x-user-email": "admin@alpha.com"}, {"x-user-email": "admin@beta.com"}
    made = _key(door, headers=alpha)
    workspace, kid, secret = integrations.parse(made["key"])
    assert workspace == "alpha-com" and _key(door, "Beta HIS", headers=beta)["key"].startswith("cik_beta-com_")

    j = _file(door, made["key"]).json()                                          # no email: the key names the workspace
    assert j["status"] == "filed"
    assert len(door.get("/ingest/cases", headers=alpha).json()) == 1 and door.get("/ingest/cases", headers=beta).json() == []
    assert len(_log(door, headers=alpha)) == 1 and _log(door, headers=beta) == []
    assert len(_stored(tmp_path / "tenants" / "alpha-com")) == 1 and _stored(tmp_path / "tenants" / "beta-com") == []
    assert door.get(f"/ingest/extractions/{j['file']['sha256']}", headers=beta).status_code == 404

    before = sorted(p.name for p in (tmp_path / "tenants").iterdir())
    for bad in (f"cik_beta-com_{kid}_{secret}", f"cik_ghost-org_{kid}_{secret}", f"cik_default_{kid}_{secret}"):
        r = _file(door, bad, BILL, "bill.txt")
        assert r.status_code == 401 and r.json() == REFUSED, bad
    assert sorted(p.name for p in (tmp_path / "tenants").iterdir()) == before and _stored(tmp_path / "tenants" / "beta-com") == []


def test_a_file_name_is_kept_safe_to_show_and_is_never_a_path():
    name = inbound_api.file_name
    assert name(None) == "" and name("") == "" and name("///") == ""
    assert name("../../etc/passwd") == "passwd" and name("a/b/c.png") == "c.png" and name("C%3A%5Cx%5Cscan.pdf") == "scan.pdf"
    assert name("na%00me\x07.pdf") == "na me .pdf" and name("  two   spaces .txt ") == "two spaces .txt"
    assert name("%E0%A4%B0%E0%A4%BF%E0%A4%AA%E0%A5%8B%E0%A4%B0%E0%A5%8D%E0%A4%9F.pdf") == "रिपोर्ट.pdf"       # a Hindi name
    assert name("%zz.pdf") == "%zz.pdf" and len(name("x" * 200)) == 200
    with pytest.raises(Exception) as e:
        name("x" * 201)
    assert e.value.status_code == 422
