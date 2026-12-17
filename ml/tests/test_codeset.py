import datetime as dt

from fastapi.testclient import TestClient

from codingict import api, codeset


def test_edition_follows_the_fiscal_year():
    assert codeset.edition_for("2026-09-30") == 2026
    assert codeset.edition_for("2026-10-01") == 2027
    assert codeset.edition_for(dt.date(2027, 3, 5)) == 2027
    assert codeset.edition_for("2027-12-31") == 2028
    assert codeset.edition_window(2027) == ("2026-10-01", "2027-09-30")


def test_fy2026_and_fy2027_are_loaded_and_answer_by_date_of_service():
    old = codeset.check("E11.9", "2026-03-01")
    assert old["edition"] == "FY2026" and old["loaded"] and old["valid"] is True
    assert old["window"] == ["2025-10-01", "2026-09-30"]
    assert codeset.check("E11.22", "2026-03-01")["valid"] is True

    ok = codeset.check("E11.9", "2027-01-15")
    assert ok["edition"] == "FY2027" and ok["loaded"] and ok["valid"] is True
    header = codeset.check("E11", "2027-01-15")
    assert header["valid"] is False and "header" in header["note"]
    assert codeset.check("ZZZ.99", "2027-01-15")["valid"] is False
    # Codes added or retired between the two editions follow the date of service.
    assert codeset.check("C78.31", "2026-03-01")["valid"] is False
    assert codeset.check("C78.31", "2027-01-15")["valid"] is True
    assert codeset.check("S23.420A", "2026-03-01")["valid"] is True
    assert codeset.check("S23.420A", "2027-01-15")["valid"] is False
    assert {"FY2026", "FY2027"} <= set(ok["available_editions"])


def test_unloaded_edition_says_unknown():
    unknown = codeset.check("E11.9", "2024-03-01")  # FY2024 is not in the repo
    assert unknown["edition"] == "FY2024" and unknown["loaded"] is False and unknown["valid"] is None
    assert "fetch_reference_data.py" in unknown["note"]


def test_endpoint():
    c = TestClient(api.app)
    r = c.get("/codeset/check", params={"code": "e11.9", "date_of_service": "2027-01-15"})
    assert r.status_code == 200 and r.json()["valid"] is True
    r = c.get("/codeset/check", params={"code": "E11.22", "date_of_service": "2026-03-01"})
    assert r.status_code == 200 and r.json()["valid"] is True and r.json()["edition"] == "FY2026"
    assert c.get("/codeset/check", params={"code": "E11.9", "date_of_service": "nope"}).status_code == 422
    loaded = c.get("/codeset/editions").json()["loaded"]
    assert "FY2026" in loaded and "FY2027" in loaded
