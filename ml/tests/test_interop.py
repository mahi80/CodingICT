"""M13 inbound readers: FHIR R4, HL7 v2 and C-CDA into one shape; refusals; and coding through the API.

Samples in interop_samples/ are synthetic, written for these tests in the standard shapes.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codingict import api, interop, market
from codingict.graph import Workspace

S = Path(__file__).parent / "interop_samples"
MODELS = Path(__file__).resolve().parents[2] / "artifacts" / "models"


def _read(name: str) -> dict:
    return interop.read((S / name).read_bytes()).to_dict()


def test_fhir_bundle():
    d = _read("fhir_bundle.json")
    assert d["source_format"] == "fhir" and d["setting"] == "outpatient"
    assert d["date_of_service"] == "2027-01-15" and d["payer"] == "Synthetic Health Plan"
    assert "Essential hypertension" in d["note_text"] and d["document_type"] == "Office visit note"
    assert any(f["id"] == "fhir.url_attachment" for f in d["findings"])
    assert d["unresolved"] == [] and "Synthetic" not in d["note_text"].split("Office")[0]
    assert "birthDate" not in str(d) and "1960" not in str(d)  # demographics are not copied


def test_fhir_composition_narrative():
    d = _read("fhir_composition.json")
    assert "Acute sinusitis, & mild cough." in d["note_text"] and "Amoxicillin 10 days" in d["note_text"]
    assert d["date_of_service"] == "2027-02-03" and set(d["unresolved"]) == {"payer", "setting"}


def test_fhir_url_attachment_is_not_fetched():
    doc = b'{"resourceType":"DocumentReference","id":"x","content":[{"attachment":{"url":"https://ehr.example/B/1"}}]}'
    d = interop.read(doc).to_dict()
    assert d["note_text"] == "" and "note text" in d["unresolved"]
    assert any(f["id"] == "fhir.url_attachment" for f in d["findings"])


def test_hl7_mdm():
    d = _read("mdm_t02.hl7")
    assert d["source_format"] == "hl7v2" and d["setting"] == "outpatient"
    assert d["date_of_service"] == "2027-01-15" and d["payer"] == "Synthetic Health Plan"
    assert "Type 2 diabetes mellitus without complications." in d["note_text"]
    assert "lisinopril & metformin.\nRecheck A1c" in d["note_text"]  # \T\ and \.br\ decoded
    assert any(f["id"] == "hl7.encapsulated" for f in d["findings"])
    assert d["source_ids"]["visit_number"] == "V9001" and "SYN123" not in str(d)


def test_hl7_oru_emergency_and_obr_date():
    d = _read("oru_ed.hl7")
    assert d["setting"] == "emergency" and d["date_of_service"] == "2027-01-16"


def test_hl7_without_a_note_is_refused():
    with pytest.raises(interop.InteropError, match="carries no note"):
        _read("adt_a01.hl7")


def test_ccda_structured():
    d = _read("ccda_structured.xml")
    assert d["source_format"] == "ccda" and d["setting"] == "outpatient"
    assert d["date_of_service"] == "2027-01-19" and d["payer"] == "Synthetic Health Plan"
    assert "Hyperlipidemia, on atorvastatin." in d["note_text"] and "LDL 98 mg/dL" in d["note_text"]
    assert "member SYN-9" not in d["note_text"]  # the payer section is not clinical text


def test_ccda_nonxml_inpatient():
    d = _read("ccda_nonxml_inpatient.xml")
    assert d["setting"] == "inpatient" and "pneumonia" in d["note_text"] and d["date_of_service"] == "2027-01-28"


def test_ccda_refuses_dtd_and_entities():
    with pytest.raises(interop.InteropError, match="DTD"):
        _read("ccda_xxe.xml")


@pytest.mark.parametrize("data, msg", [
    (b"hello", "not a FHIR"), (b"{not json", "not valid FHIR"), (b'{"resourceType":"Patient"}', "no DocumentReference"),
    (b"<ClinicalDocument xmlns='urn:hl7-org:v3'><oops>", "well-formed"), (b"{" + b" " * interop.MAX_BYTES, "larger"),
])
def test_unreadable(data, msg):
    with pytest.raises(interop.InteropError, match=msg):
        interop.read(data)


def test_iso_date():
    assert interop.iso_date("20270119143000-0500") == "2027-01-19"
    assert interop.iso_date("2027-01-15T09:30:00Z") == "2027-01-15"
    assert interop.iso_date("2027") is None and interop.iso_date("") is None


@pytest.fixture
def client(tmp_path, monkeypatch):
    shutil.copytree(MODELS, tmp_path / "models")
    market.set_market(tmp_path, "US", "admin@x")
    w = Workspace(tmp_path)
    monkeypatch.setattr(api, "ws", lambda: w)
    return TestClient(api.app)


def test_api_read_and_code(client):
    r = client.post("/interop/read", content=(S / "mdm_t02.hl7").read_bytes())
    assert r.status_code == 200 and r.json()["payer"] == "Synthetic Health Plan"
    r = client.post("/interop/code", content=(S / "ccda_structured.xml").read_bytes(), headers={"x-user-email": "c@x"})
    j = r.json()
    assert r.status_code == 200 and j["status"] == "coded" and j["encounter"]["encounter_id"]
    assert j["encounter"].get("case_id") and j["payer"] is None and "not in the payer master" in j["notes"][0]


def test_api_routes_inpatient_and_emergency_to_a_coder_in_the_documents_queue(client):
    """They are not coded on their own: each becomes a case waiting in the documents queue, with the reason (TODO 93)."""
    for name, setting in (("ccda_nonxml_inpatient.xml", "inpatient"), ("oru_ed.hl7", "emergency")):
        j = client.post("/interop/code", content=(S / name).read_bytes()).json()
        assert j["status"] == "route_to_person" and f"does not code {setting} visits" in j["reason"]
        assert "queue 'documents'" in j["reason"]
        eid = j["encounter"]["encounter_id"]
        view = client.get(f"/encounters/{eid}").json()
        assert view["status"] == "pending_review" and view["pending"]["queue"] == "documents"
        assert any(f"does not code {setting} visits" in r for r in view["pending"]["reasons"])


def test_api_refusals(client):
    assert client.post("/interop/read", content=b"hello").status_code == 422
    assert client.post("/interop/read?format=pdf", content=b"x").status_code == 422
    assert client.post("/interop/read", content=(S / "ccda_xxe.xml").read_bytes()).status_code == 422
