import pytest
from fastapi.testclient import TestClient

from codingict import api, bill, claimout, cptdata, kgraph, refdata, retrieval, tenant
from codingict.api import app

CLAIM = {"encounter_id": "e1", "icd10": [{"code": "E11.9", "title": "T2DM"}, {"code": "I10", "title": "HTN"}],
         "em": {"code": "99214", "title": "Office visit, moderate"}, "source": "coder"}

BILL = """City Care Hospital
Patient Name: Test Patient
UHID: UH123456
Policy No: P-998877   TPA: Medi Assist
Date of Admission: 12/11/2026
Date of Discharge: 15-11-2026
Diagnosis: Type 2 diabetes E11.9, hypertension I10
Room Rent (3 days) 12,000.00
Surgeon Fees 20,000.00
Pharmacy 5,500.50
Pathology and X-ray 3,000.00
CGST 9% 450.00
Grand Total 40,950.50
"""


def test_fhir_and_x12_carry_the_codes_and_list_what_is_missing():
    f = claimout.to_fhir(CLAIM)
    types = [e["resource"]["resourceType"] for e in f["entry"]]
    assert types.count("Condition") == 2 and types[-1] == "Claim" and "Claim.patient" in f["missing"]
    assert f["entry"][-1]["resource"]["diagnosis"][0]["type"][0]["coding"][0]["code"] == "principal"
    x = claimout.to_x12_837p(CLAIM)
    assert x["segments"][0] == "HI*ABK:E119*ABF:I10~" and "SV1*HC:99214" in x["segments"][1]
    with pytest.raises(ValueError):
        claimout.to_fhir({"encounter_id": "x", "icd10": []})


def test_bill_extraction_and_reconciliation():
    b = bill.parse_bill(BILL)
    assert b["patient"] == "Test Patient" and b["tpa_or_insurer"] == "Medi Assist"
    assert b["admission_date"] == "12/11/2026" and b["discharge_date"] == "15-11-2026"
    assert b["line_total"] == 40500.5 and b["bill_total"] == 40950.5 and b["tax"] == 450.0 and b["checks"]["ok"]
    assert {"E11.9", "I10"} <= set(b["icd10_codes"]) and b["category_totals"]["pharmacy"] == 5500.5
    numbered = bill.parse_bill(BILL.replace("Test Patient", "Test Patient 7"))   # a trailing id digit is not a charge
    assert numbered["line_total"] == 40500.5 and numbered["checks"]["ok"]
    bad = bill.parse_bill(BILL.replace("40,950.50", "50,000.00"))
    assert not bad["checks"]["ok"]
    assert bill.check_eligibility("P1", "x")["status"] == "not_configured"


def test_retrieval_expands_through_the_graph(monkeypatch):
    codes = {"E11.21": {"code": "E11.21", "title": "Type 2 diabetes with diabetic nephropathy", "billable": True},
             "E11.22": {"code": "E11.22", "title": "Type 2 diabetes with diabetic chronic kidney disease", "billable": True},
             "I10": {"code": "I10", "title": "Essential primary hypertension", "billable": True}}
    monkeypatch.setattr(refdata, "icd10cm", lambda: ("t", codes))
    monkeypatch.setattr(kgraph, "icd_graph", lambda: kgraph.build_icd_graph(codes))
    retrieval.retriever.cache_clear()
    try:
        hits = retrieval.retrieve("diabetic kidney disease")
        assert hits[0]["code"] == "E11.22" and "E11.21" in hits[0]["siblings"] and hits[0]["parent"] == "E11.2"
    finally:
        retrieval.retriever.cache_clear()


def test_cpt_needs_a_licensed_file_except_em(monkeypatch, tmp_path):
    assert cptdata.is_valid("99214") is True
    monkeypatch.setattr(refdata, "ROOT", tmp_path)
    cptdata.table.cache_clear()
    assert cptdata.is_valid("93000") is None
    (tmp_path / "cpt").mkdir()
    (tmp_path / "cpt" / "cpt.tsv").write_text("93000\tECG\n")
    cptdata.table.cache_clear()
    assert cptdata.is_valid("93000") is True and cptdata.is_valid("12345") is False
    cptdata.table.cache_clear()


def test_tenants_get_separate_workspaces(monkeypatch, tmp_path):
    assert tenant.from_email("a@Acme.co.in") == "acme-co-in" and tenant.from_email("nope") is None
    monkeypatch.setenv("MULTI_TENANT", "1")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    api.ws.cache_clear()
    try:
        c = TestClient(app)
        assert c.get("/tenant").status_code == 401
        a = c.get("/tenant", headers={"x-user-email": "x@alpha.com"}).json()
        assert a == {"multi_tenant": True, "tenant": "alpha-com"}
        t1 = tenant.root_for(tmp_path, "alpha-com")
        t2 = tenant.root_for(tmp_path, "beta-com")
        assert t1 != t2 and (tmp_path / "tenants" / "alpha-com").is_dir()
        with pytest.raises(ValueError):
            tenant.root_for(tmp_path, "../x")
    finally:
        api.ws.cache_clear()
