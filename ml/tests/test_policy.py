import json
import pathlib

import pytest

from codingict import bill, policy

ROOT = pathlib.Path(__file__).resolve().parents[2]
POL = json.loads((ROOT / "data/demo/policy_1.json").read_text())


def _bill():
    return bill.parse_bill((ROOT / "data/demo/bills/bill_1.txt").read_text())


def test_demo_bill_worked_by_hand():
    r = policy.calculate(_bill(), POL)
    t = r["totals"]
    # room 13,500 / 3 days = 4,500 > cap 3,500: room limited to 10,500, ratio 3500/4500 = 0.7778
    # consultation 2,500 -> 1,944.44; investigation 1,650 -> 1,283.33; surgery 18,000 -> 14,000; pharmacy 8,750 -> capped 8,000
    assert [s["step"] for s in r["steps"]][:3] == ["non-payable items", "room rent cap", "proportionate deduction"]
    by = {l["description"]: l["allowed"] for l in r["lines"]}
    assert by["Room Rent (3 days)"] == 10500.0 and by["Surgeon Fees"] == 14000.0 and by["Pharmacy"] == 8000.0
    lines = 10500 + 1944.44 + 8000 + 1283.33 + 14000
    assert t["allowed_before_copay"] == pytest.approx(lines + 2220 * lines / 44400, abs=0.05)
    assert t["copay"] == pytest.approx(t["allowed_before_copay"] * 0.10, abs=0.01)
    assert t["payable"] == pytest.approx(t["allowed_before_copay"] - t["copay"], abs=0.01)
    assert t["patient_share"] == pytest.approx(46620 - t["payable"], abs=0.01)
    assert r["estimate"] is True and "Not a claim decision" in r["disclaimer"]


def test_nothing_is_excluded_unless_the_policy_says_so():
    b = _bill()
    b["items"].append({"description": "Registration charges", "amount": 500.0, "category": "other"})
    base = dict(POL, non_payable=[])
    assert next(l for l in policy.calculate(b, base)["lines"] if "Registration" in l["description"])["allowed"] == 500.0
    r = policy.calculate(b, POL)
    line = next(l for l in r["lines"] if "Registration" in l["description"])
    assert line["allowed"] == 0 and "item 4" in line["reasons"][0]


def test_no_proportionate_deduction_when_policy_does_not_ask():
    r = policy.calculate(_bill(), dict(POL, proportionate_deduction=False))
    assert next(l for l in r["lines"] if l["description"] == "Surgeon Fees")["allowed"] == 18000.0


def test_sum_insured_caps_the_payable():
    r = policy.calculate(_bill(), dict(POL, sum_insured=20000, used_sum_insured=5000))
    assert r["totals"]["payable"] == 15000.0


def test_missing_room_days_is_a_warning_not_a_guess():
    b = _bill()
    for i in b["items"]:
        i["description"] = i["description"].replace("(3 days)", "")
    r = policy.calculate(b, POL)
    assert any("Room days" in w for w in r["warnings"])
    assert policy.calculate(b, POL, room_days=3)["totals"]["payable"] < r["totals"]["payable"]


def test_bad_policy_is_rejected():
    with pytest.raises(ValueError):
        policy.calculate(_bill(), {"copay_pct": 10})
    with pytest.raises(ValueError):
        policy.calculate(_bill(), dict(POL, copay_pct=150))


def test_route(monkeypatch):
    from fastapi.testclient import TestClient
    from codingict import api
    c = TestClient(api.app)
    h = {"x-user-email": "u@x.com"}
    r = c.post("/intake/policy-calc", json={"bill": _bill(), "policy": POL}, headers=h)
    assert r.status_code == 200 and r.json()["estimate"] is True
    assert c.post("/intake/policy-calc", json={"bill": _bill()}, headers=h).status_code == 422
