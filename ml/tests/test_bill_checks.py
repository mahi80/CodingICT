from pathlib import Path

from codingict.bill import parse_bill

ROOT = Path(__file__).resolve().parents[2]
HEAD = """SYNTHETIC DEMO DATA - not a real patient
Demo Hospital (fictional)
Patient Name: Demo Patient 9
Date of Admission: 10/11/2026
Date of Discharge: 12/11/2026
"""


def _kinds(text):
    return [c["check"] for c in parse_bill(text)["checks"]["line_checks"]]


def test_shipped_demo_bills_pass_every_check():
    for i in range(1, 6):
        b = parse_bill((ROOT / f"data/demo/bills/bill_{i}.txt").read_text())
        assert b["checks"]["line_checks"] == [], (i, b["checks"])


def test_quantity_times_rate_mismatch_is_flagged_with_the_numbers():
    b = parse_bill(HEAD + "Pharmacy 10 x 675.00 7,750.00\nInjection 2 @ 450.00 900.00\nGrand Total 8,650.00\n")
    lc = b["checks"]["line_checks"]
    assert [c["check"] for c in lc] == ["quantity_x_rate"]
    assert lc[0]["expected"] == 6750.0 and lc[0]["billed"] == 7750.0
    assert not b["checks"]["ok"] and any("10 x 675.00 = 6,750.00" in f for f in b["checks"]["findings"])


def test_room_days_beyond_the_stay_and_duplicates_and_dates():
    assert "room_days" in _kinds(HEAD + "Room Rent (5 days) 15,000.00\nGrand Total 15,000.00\n")
    assert "room_days" not in _kinds(HEAD + "Room Rent (3 days) 9,000.00\nGrand Total 9,000.00\n")   # 2 nights + 1
    assert "duplicate" in _kinds(HEAD + "ECG 500.00\nECG 500.00\nGrand Total 1,000.00\n")
    bad_dates = HEAD.replace("12/11/2026", "08/11/2026") + "ECG 500.00\nGrand Total 500.00\n"
    assert "dates" in _kinds(bad_dates)
