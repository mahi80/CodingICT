import datetime as dt

from fastapi.testclient import TestClient

from codingict import api, codeset


def test_edition_follows_the_fiscal_year():
    assert codeset.edition_for("2026-09-30") == 2026
    assert codeset.edition_for("2026-10-01") == 2027
    assert codeset.edition_for(dt.date(2027, 3, 5)) == 2027
    assert codeset.edition_for("2027-12-31") == 2028
    assert codeset.edition_window(2027) == ("2026-10-01", "2027-09-30")


def test_loaded_edition_answers_and_unloaded_edition_says_unknown():
    ok = codeset.check("E11.9", "2027-01-15")
    assert ok["edition"] == "FY2027" and ok["loaded"] and ok["valid"] is True
    header = codeset.check("E11", "2027-01-15")
    assert header["valid"] is False and "header" in header["note"]
    assert codeset.check("ZZZ.99", "2027-01-15")["valid"] is False
    old = codeset.check("E11.9", "2026-03-01")  # FY2026 is not in the repo
    assert old["edition"] == "FY2026" and old["loaded"] is False and old["valid"] is None
    assert "fetch_reference_data.py" in old["note"]


def test_endpoint():
    c = TestClient(api.app)
    r = c.get("/codeset/check", params={"code": "e11.9", "date_of_service": "2027-01-15"})
    assert r.status_code == 200 and r.json()["valid"] is True
    assert c.get("/codeset/check", params={"code": "E11.9", "date_of_service": "nope"}).status_code == 422
    assert "FY2027" in c.get("/codeset/editions").json()["loaded"]
