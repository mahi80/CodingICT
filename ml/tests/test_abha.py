"""ABHA number and ABHA address: read in the ways people write them, checked for shape (no public check digit)."""
from codingict.ingest.assemble import abha_number, identity, valid_abha_address, valid_abha_number


def test_abha_number_forms():
    assert abha_number("ABHA: 91-1234-5678-9012") == "91-1234-5678-9012"
    assert abha_number("ABHA No. 91 1234 5678 9012") == "91-1234-5678-9012"
    assert abha_number("Health ID: 91123456789012") == "91-1234-5678-9012"
    assert abha_number("Phone 91123456789012") is None                 # 14 digits with no ABHA label: not taken
    assert abha_number("ABHA: 911234567890123") is None                # 15 digits
    assert valid_abha_number("91-1234-5678-9012") and not valid_abha_number("91-1234-5678")


def test_abha_address():
    assert valid_abha_address("ramesh.joshi@abdm") and valid_abha_address("91123456789012@sbx")
    assert not valid_abha_address("ramesh@gmail.com") and not valid_abha_address("@abdm")
    i = identity("Patient Name: Ramesh Joshi\nABHA address: Ramesh.Joshi@abdm\nABHA No 91 1234 5678 9012")
    assert i["abha_address"] == "ramesh.joshi@abdm" and i["abha"] == "91-1234-5678-9012"


def test_cases_match_on_the_abha_address(tmp_path):
    from codingict.ingest.assemble import Cases
    c = Cases(tmp_path / "cases.sqlite")
    a = c.attach({"sha256": "a" * 64, "filename": "a.txt", "type": "invoice"}, identity("Patient Name: R Joshi\nramesh.j@abdm"))
    b = c.attach({"sha256": "b" * 64, "filename": "b.txt", "type": "lab_report"}, identity("Lab report\nramesh.j@abdm"))
    assert b["case"]["id"] == a["case"]["id"] and b["how"] == "ABHA address"
    assert c.strong_match(identity("ramesh.j@abdm"))["id"] == a["case"]["id"]
