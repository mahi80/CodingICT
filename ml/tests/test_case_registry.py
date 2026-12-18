"""Milestone 1: one canonical case ties an encounter's US claim, India claim and corrections together, per tenant."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from codingict import api
from codingict.case_registry import CaseRegistry, CaseRegistryError, hospital_ref


def _new(r, **k):
    return r.create("a@x.example", market=k.get("market", "IN"), payer="Demo insurer", product="demo-policy-1",
                    service_date="2026-12-01", setting="inpatient", organisation=hospital_ref("Demo Hospital (fictional)"))


def test_links_are_unique_and_events_recorded(tmp_path):
    r = CaseRegistry(tmp_path / "c.sqlite", "alpha")
    a, b = _new(r), _new(r)
    r.link(a["case_id"], "encounter", "enc-1", "a@x.example")
    r.link(a["case_id"], "encounter", "enc-1", "a@x.example")          # same link again: no-op
    with pytest.raises(CaseRegistryError):                              # a record belongs to one case
        r.link(b["case_id"], "encounter", "enc-1", "a@x.example")
    with pytest.raises(CaseRegistryError):
        r.link(a["case_id"], "not-a-surface", "x", "a@x.example")
    with pytest.raises(LookupError):
        r.link("case-missing", "encounter", "enc-2", "a@x.example")
    got = r.get(a["case_id"])
    assert [l["source_id"] for l in got["links"]] == ["enc-1"]
    assert [e["kind"] for e in got["events"]] == ["created", "linked"]
    assert got["organisation"]["kind"] == "hospital" and got["country"] == "IN"


def test_attach_reuses_the_encounters_case(tmp_path):
    r = CaseRegistry(tmp_path / "c.sqlite", "alpha")
    kw = dict(market="IN", payer="p", product="q", service_date="2026-12-01", setting="inpatient",
              organisation=hospital_ref("H"))
    one = r.attach("a@x", "tpa_claim", "tpa-1", via=("encounter", "enc-9"), **kw)
    two = r.attach("a@x", "us_claim", "us-1", via=("encounter", "enc-9"), **{**kw, "market": "US"})
    assert one["case_id"] == two["case_id"]
    assert {(l["source"], l["source_id"]) for l in r.get(one["case_id"])["links"]} == {
        ("encounter", "enc-9"), ("tpa_claim", "tpa-1"), ("us_claim", "us-1")}
    alone = r.attach("a@x", "tpa_claim", "tpa-2", via=("encounter", None), **kw)   # no encounter: its own case
    assert alone["case_id"] != one["case_id"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("MULTI_TENANT", "1")
    monkeypatch.delenv("TENANT_SOURCE", raising=False)
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    (tmp_path / "models").mkdir()
    api.ws.cache_clear()
    yield TestClient(api.app)
    api.ws.cache_clear()


A = {"x-user-email": "desk@alpha.example"}
B = {"x-user-email": "desk@beta.example"}


def test_api_links_claims_and_keeps_cases_in_their_tenant(client):
    from codingict.rcm_api import SYNTHETIC
    us = client.post("/rcm/claims", headers=A, json={**SYNTHETIC, "service_date": "2026-12-01",
                                                     "diagnoses": ["E11.9"], "em_code": "99213"})
    assert us.status_code == 200, us.text
    cid = us.json()["case_id"]
    assert cid
    india = client.post("/tpa/claims", headers=A, json={"patient": "Synthetic Patient", "hospital": "Demo Hospital (fictional)",
                                                        "policy_id": "demo-policy-1", "diagnosis": "synthetic",
                                                        "estimate": 1000, "planned_days": 1})
    assert india.status_code == 200, india.text
    assert india.json()["case_id"] and india.json()["case_id"] != cid   # no shared encounter: separate cases
    case = client.get(f"/case/{cid}", headers=A).json()
    assert case["market"] == "US" and [l["source"] for l in case["links"]] == ["us_claim"]
    assert client.get(f"/case/lookup?source=us_claim&source_id={us.json()['id']}", headers=A).json()["case_id"] == cid
    assert client.get(f"/case/{cid}", headers=B).status_code == 404
    assert client.get("/case", headers=B).json() == []


def test_backfill_links_existing_claims_once(tmp_path):
    from codingict.case_registry import backfill
    from codingict.e2e import load_policy
    from codingict.rcm.claims import UsClaims
    from codingict.rcm_api import SYNTHETIC
    from codingict.tpa import Claims
    us = UsClaims(tmp_path / "u.sqlite")
    u = us.create("a@x", {**SYNTHETIC, "service_date": "2026-12-01"},
                  {"diagnoses": ["E11.9"], "em_code": "99213", "encounter_id": "enc-5"})
    tp = Claims(tmp_path / "t.sqlite")
    k = tp.request("hospital:demo", "P", "Demo Hospital (fictional)", load_policy("demo-policy-1"), "demo-policy-1",
                   "synthetic", 100.0, 1, "enc-5")
    r = CaseRegistry(tmp_path / "c.sqlite", "alpha")
    full = [tp.get(c["id"]) for c in tp.list()]
    assert backfill(r, us.list(), full) == {"us_claim": 1, "tpa_claim": 1}
    assert backfill(r, us.list(), full) == {"us_claim": 0, "tpa_claim": 0}
    assert r.case_of("us_claim", u["id"]) == r.case_of("tpa_claim", k["id"]) == r.case_of("encounter", "enc-5")


def test_two_tenants_in_one_store_never_see_each_other(tmp_path):
    """The PostgreSQL case: all tenants share one database, so isolation must come from the queries."""
    path = tmp_path / "shared.sqlite"
    a, b = CaseRegistry(path, "alpha"), CaseRegistry(path, "beta")
    ca = _new(a)
    a.link(ca["case_id"], "us_claim", "us-1", "a@x")
    assert b.list() == []
    with pytest.raises(LookupError):
        b.get(ca["case_id"])
    with pytest.raises(LookupError):
        b.link(ca["case_id"], "us_claim", "us-2", "b@x")
    assert b.case_of("us_claim", "us-1") is None
    cb = _new(b)
    b.link(cb["case_id"], "us_claim", "us-1", "b@x")       # the same record id in another tenant is its own
    assert a.case_of("us_claim", "us-1") == ca["case_id"]


def test_cases_page_files_and_outbox_messages_join_cases(client):
    note = ("Patient: Synthetic Person\nHospital ID: DEMO88888\nAdmission date: 2026-11-12\n"
            "Assessment: type 2 diabetes.").encode()
    r = client.post("/ingest/document?filename=a.txt&assemble=true", headers=A, content=note).json()
    assert r["assembly"]["segments"][0]["canonical_case_id"] is None        # no market chosen: left unlinked
    client.post("/market", headers=A, json={"market": "IN"})
    r = client.post("/ingest/document?filename=b.txt&assemble=true", headers=A,
                    content=note.replace(b"DEMO88888", b"DEMO99999")).json()
    cid = r["assembly"]["segments"][0]["canonical_case_id"]
    case = client.get(f"/case/{cid}", headers=A).json()
    assert case["market"] == "IN" and case["patient_ref"] == "DEMO99999" and case["metadata"]["pending"]
    assert [l["source"] for l in case["links"]] == ["intake"]

    from codingict import tenant as tenancy
    from codingict.case_registry import link_to_encounter_case, registry
    tok = tenancy.current.set("alpha-example")
    try:
        registry().link(cid, "encounter", "enc-77", "a@x")
        assert link_to_encounter_case("outbox", "msg-1", "enc-77", "a@x") == cid
        assert link_to_encounter_case("outbox", "msg-2", "enc-none", "a@x") is None   # no case is created for it
    finally:
        tenancy.current.reset(tok)
    assert {l["source"] for l in client.get(f"/case/{cid}", headers=A).json()["links"]} == {"intake", "encounter", "outbox"}
