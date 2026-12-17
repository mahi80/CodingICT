import pyreadstat
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from codingict import intake, sas_connector
from codingict.api import app

PROGRAM = """
libname clin '/data/clinical';
/* diabetes map E11.9 in a comment should still count as text but not logic */
proc format;
  value $dxgrp 'E11.9'='Diabetes' 'I10'='Hypertension' other='Other';
run;
%macro flag(x); %mend;
data clin.coded; set clin.notes;
  if index(note,'diabetes') then dx='E11.9';
run;
"""


def _xpt(tmp_path):
    df = pd.DataFrame({"encounter_id": ["a1", "a2"], "note": ["Type 2 diabetes, metformin continued, A1c due in three months.", "hi"]})
    p = tmp_path / "n.xpt"
    pyreadstat.write_xport(df, str(p), table_name="NOTES")
    return p.read_bytes()


def test_xpt_dataset_goes_through_batch_preview(tmp_path):
    out = sas_connector.parse_dataset(_xpt(tmp_path), "n.xpt")
    assert out["source"]["format"] == "xpt" and out["count"] == 2 and out["usable"] == 1
    assert out["note_column"].lower() == "note"


def test_program_formats_codes_and_gaps():
    p = sas_connector.parse_program(PROGRAM)
    assert p["formats"]["dxgrp"]["E11.9"] == "Diabetes" and p["format_entries"] >= 2
    assert "E11.9" in p["icd10_codes"] and p["macros"] == ["flag"]
    assert p["logic_rules"] == 1 and p["libraries"][0]["name"] == "clin"
    assert any("not converted" in f for f in p["not_converted"])


def test_http_and_bad_files(tmp_path):
    c = TestClient(app)
    r = c.post("/intake/sas?filename=n.xpt", content=_xpt(tmp_path))
    assert r.status_code == 200 and r.json()["usable"] == 1
    assert c.post("/intake/sas-program", content=PROGRAM.encode()).json()["format_entries"] >= 2
    assert c.post("/intake/sas?filename=n.sas7bdat", content=b"not sas").status_code == 422
    with pytest.raises(intake.IntakeError):
        sas_connector.kind(b"zzz", "x.txt")
