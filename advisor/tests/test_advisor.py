from pathlib import Path

from fastapi.testclient import TestClient

from advisor import extract, report, scenarios
from advisor.app import app

TEXT = (Path(__file__).parent / "sample_wording.txt").read_text()


def terms():
    return extract.extract([TEXT])


def test_extracts_each_term_with_its_sentence():
    t = terms()
    assert t["sum_insured"]["value"] == 500000
    assert t["room_rent"]["value"] == {"kind": "pct", "pct": 1.0}
    assert t["proportionate_deduction"]["value"] is True
    assert t["copay_age"]["value"] == {"pct": 20.0, "age_from": 61}
    assert t["ped_wait_months"]["value"] == 36 and t["specific_wait_months"]["value"] == 24
    assert t["initial_wait_days"]["value"] == 30
    assert t["consumables"]["value"] == {"covered": False}
    assert t["pre_hosp_days"]["value"] == 30 and t["post_hosp_days"]["value"] == 60
    assert t["maternity_excluded"]["value"] is True
    assert t["sub_limits"]["cataract"]["amount"] == 40000
    assert t["sub_limits"]["knee or joint replacement"]["amount"] == 150000
    assert "1% of the sum insured" in t["room_rent"]["quote"] and t["room_rent"]["page"] == 1


def test_flags_explain_room_cap_and_age_copay():
    f = report.flags(terms(), age=65)
    titles = [x["title"] for x in f]
    assert "Room rent is capped at ₹5,000 a day" in titles
    assert any("20% of every bill once the insured is 61" in x for x in titles)
    assert f[0]["level"] == "high"


def test_single_room_triggers_proportionate_deduction():
    r = scenarios.run(terms(), "appendix", room="single", city="metro", months_held=40)
    assert not r["not_covered"]
    assert r["insurer_pays"] + r["you_pay"] == r["billed"]
    cut_lines = {x["line"] for x in r["reasons"]}
    assert any("Room rent" in l for l in cut_lines) and any("Surgeon" in l for l in cut_lines)
    assert not any("Pharmacy" in l for l in cut_lines)          # pharmacy is not cut proportionately
    ward = scenarios.run(terms(), "appendix", room="ward", city="metro", months_held=40)
    assert ward["you_pay"] < r["you_pay"]


def test_waiting_periods_block_and_sub_limits_cap():
    early = scenarios.run(terms(), "knee", months_held=12)
    assert early["not_covered"] and early["insurer_pays"] == 0
    later = scenarios.run(terms(), "knee", room="ward", months_held=30)
    assert not later["not_covered"] and later["insurer_pays"] <= 150000
    ped = scenarios.run(terms(), "dengue", months_held=12, existing_condition=True)
    assert ped["not_covered"]
    assert not scenarios.run(terms(), "dengue", months_held=12)["not_covered"]


def test_api_text_and_scenario():
    c = TestClient(app)
    a = c.post("/api/analyse", data={"text": TEXT, "age": "40"}).json()
    assert a["terms"]["sum_insured"]["value"] == 500000 and a["flags"]
    s = c.post("/api/scenario", json={"terms": a["terms"], "scenario": "cataract", "room": "ward", "months_held": 30}).json()
    assert s["insurer_pays"] <= 40000
    assert c.post("/api/analyse", data={"text": "too short"}).status_code == 422
    assert c.get("/").status_code == 200


def test_wrapped_pdf_style_lines_still_read():
    wrapped = TEXT.replace("up to 1% of the sum insured", "up to 1% of the \nsum insured")
    assert extract.extract([wrapped])["room_rent"]["value"] == {"kind": "pct", "pct": 1.0}
