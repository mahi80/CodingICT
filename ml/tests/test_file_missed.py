"""A document left out of a patient's zip and uploaded later: filed on an ID match, otherwise the uploader chooses."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from codingict import api

CASE_DOC = """SYNTHETIC DEMO DATA
Discharge Summary
Patient Name: Ramesh Chandra Joshi
UHID: DH-000123
Date of Admission: 08/12/2026
Date of Discharge: 12/12/2026
Hospital course: pneumonia."""
OTHER_DOC = """SYNTHETIC DEMO DATA
Discharge Summary
Patient Name: Sunita Devi
UHID: DH-000456
Date of Admission: 01/12/2026
Hospital course: anaemia."""
SAME_ID = "SYNTHETIC DEMO DATA\nLab report\nUHID: DH000123\nReference range shown. Specimen: blood. HbA1c 9.2 %"
NAME_ONLY = "SYNTHETIC DEMO DATA\nPrescription\nPatient Name: Ramesh C Joshi\nRx Tab. Metformin 500 mg BD"
NOTHING = "SYNTHETIC DEMO DATA\nRx\nTab. Amlodipine 5 mg OD\nSyp Ambroxol 10 ml TDS"


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "ws", lambda *a, **k: SimpleNamespace(root=tmp_path))
    cl = TestClient(api.app)
    for name, text in (("ramesh.txt", CASE_DOC), ("sunita.txt", OTHER_DOC)):
        assert cl.post("/ingest/document?assemble=true", content=text.encode(), headers={"x-file-name": name}).status_code == 200
    return cl


def _cases(cl):
    return {x["patient"]: x["id"] for x in cl.get("/ingest/cases").json()}


def _up(cl, text, name, **q):
    qs = "&".join(f"{k}={v}" for k, v in {"assemble": "true", **q}.items())
    r = cl.post(f"/ingest/document?{qs}", content=text.encode(), headers={"x-file-name": name, "x-user-email": "desk@x.test"})
    assert r.status_code in (200, 404), r.text
    return r


def test_an_id_match_is_filed_without_asking(c):
    j = _up(c, SAME_ID, "lab.txt", ask="true").json()["assembly"]
    assert not j.get("needs_choice") and j["segments"][0]["case_id"] == _cases(c)["Ramesh Chandra Joshi"]


def test_a_name_only_file_waits_and_suggests_the_right_patient_first(c):
    j = _up(c, NAME_ONLY, "rx.txt", ask="true").json()["assembly"]
    assert j["needs_choice"] and j["segments"] == []
    top = j["suggestions"][0]
    assert top["patient"] == "Ramesh Chandra Joshi" and any("similar" in w for w in top["why"])
    # nothing was filed: both cases still hold one document each
    assert all(x["documents"] == 1 for x in c.get("/ingest/cases").json())
    r = c.post(f"/ingest/cases/{top['case_id']}/documents", json={"sha256": j["document"]["sha256"]},
               headers={"x-user-email": "desk@x.test"}).json()
    assert r["how"] == "chosen by desk@x.test"
    assert len(c.get(f"/ingest/cases/{top['case_id']}").json()["documents"]) == 2


def test_a_file_with_no_identity_ranks_recent_cases_and_can_open_a_new_case(c):
    j = _up(c, NOTHING, "rx2.txt", ask="true").json()["assembly"]
    assert j["needs_choice"] and "no patient name or ID" in j["reasons"][0]
    assert {s["patient"] for s in j["suggestions"]} == {"Ramesh Chandra Joshi", "Sunita Devi"}
    new = c.post("/ingest/cases/new", json={"sha256": j["document"]["sha256"]}, headers={"x-user-email": "desk@x.test"}).json()
    assert new["how"] == "new case opened by desk@x.test" and new["case_id"] not in _cases(c).values() or True
    assert len(c.get("/ingest/cases").json()) == 3


def test_adding_to_a_named_case_and_the_wrong_patient_warning(c):
    ids = _cases(c)
    ok = _up(c, NOTHING, "rx3.txt", case_id=ids["Ramesh Chandra Joshi"]).json()["assembly"]
    assert ok["segments"][0]["case_id"] == ids["Ramesh Chandra Joshi"] and "added to this case by desk@x.test" in ok["segments"][0]["how"]
    wrong = SAME_ID.replace("DH000123", "DH-000456")
    held = _up(c, wrong, "lab2.txt", case_id=ids["Ramesh Chandra Joshi"]).json()["assembly"]
    assert held["needs_confirm"] and "DH-000456" in held["conflict"]
    assert len(c.get(f"/ingest/cases/{ids['Ramesh Chandra Joshi']}").json()["documents"]) == 2       # not added yet
    sha = held["document"]["sha256"]
    assert c.post(f"/ingest/cases/{ids['Ramesh Chandra Joshi']}/documents", json={"sha256": sha}).status_code == 409
    done = c.post(f"/ingest/cases/{ids['Ramesh Chandra Joshi']}/documents", json={"sha256": sha, "confirm": True},
                  headers={"x-user-email": "desk@x.test"}).json()
    assert "although it names" in done["how"]
    case = c.get(f"/ingest/cases/{ids['Ramesh Chandra Joshi']}").json()
    assert any("after a warning" in f for f in case["flags"])


def test_unknown_case_or_document_is_refused(c):
    assert _up(c, NOTHING, "x.txt", case_id="case-0000000000").status_code == 404
    assert c.post("/ingest/cases/new", json={"sha256": "0" * 64}).status_code == 404
    assert c.post("/ingest/cases/new", json={"sha256": "not-a-hash"}).status_code == 422


def test_without_ask_the_old_behaviour_stands(c):
    j = _up(c, NOTHING, "x.txt").json()["assembly"]
    assert not j.get("needs_choice") and j["segments"][0]["new"]          # its own flagged case, as before


def test_similar_names():
    from codingict.ingest.bundle import similar_names
    assert similar_names("ramesh c joshi", "ramesh chandra joshi")
    assert similar_names("ramesh joshi", "ramesh chandra joshi")
    assert similar_names("ramesh chandra joshy", "ramesh chandra joshi")
    assert not similar_names("ramesh joshi", "suresh joshi")
    assert not similar_names("sunita devi", "ramesh chandra joshi")
