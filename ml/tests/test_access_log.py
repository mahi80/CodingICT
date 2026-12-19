"""HIPAA audit controls: every read of patient data is recorded per tenant, without the data itself, in a
tamper-evident log only admins can read."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from codingict import access_log, api
from codingict.assurance import TamperedError


@pytest.mark.parametrize("method,path,kind", [
    ("GET", "/encounters/enc-1", "encounter"), ("GET", "/encounters/enc-1/claim/fhir", "encounter"),
    ("POST", "/intelligence/check/enc-1", "encounter"), ("GET", "/qa/items/enc-1/note", "encounter"),
    ("GET", "/ingest/extractions/" + "a" * 64, "document"), ("GET", "/case/case-9", "case"),
    ("GET", "/rcm/claims/uc-1", "us_claim"), ("GET", "/tpa/claims/tpa-1/letter/settlement", "tpa_claim")])
def test_patient_data_paths_are_recognised(method, path, kind):
    assert access_log.subject(method, path)[0] == kind


@pytest.mark.parametrize("method,path", [("GET", "/encounters"), ("GET", "/case/lookup"), ("GET", "/health"),
                                         ("POST", "/encounters/enc-1/review"), ("GET", "/rcm/claims")])
def test_other_paths_are_not_logged(method, path):
    assert access_log.subject(method, path) is None


def test_a_read_by_a_sending_system_is_recorded_only_when_the_handler_names_the_record(tmp_path):
    """The address of a system's read-back holds a message id, and anyone can call it with a made-up key: the
    patterns must not match it, or callers without a key could fill a workspace's log. The handler records the read
    itself, once it has checked the key and given the codes (inbound_api._disclosed)."""
    path = "/inbound/messages/in-0123456789abcdef"
    assert access_log.subject("GET", path) is None and access_log.record(tmp_path, "GET", path, None, 200) is None
    e = access_log.record(tmp_path, "GET", path, "system:Ward EHR", 200, ("encounter", "enc-1"))
    assert (e["actor"], e["subject"], e["record"], e["path"]) == ("system:ward ehr", "encounter", "enc-1", path)
    assert access_log.query(tmp_path, record_id="enc-1")["matched"] == 1 and access_log.log(tmp_path).verify()["ok"]


def test_reads_are_logged_without_content_and_the_log_is_tamper_evident(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    api.ws.cache_clear()
    c = TestClient(api.app)
    assert c.get("/encounters/enc-nope", headers={"x-user-email": "Coder@H.example"}).status_code == 404
    c.get("/encounters", headers={"x-user-email": "coder@h.example"})
    r = c.get("/audit/access", headers={"x-user-email": "admin@h.example"}).json()
    assert r["matched"] == 1 and r["chain"]["ok"]
    e = r["entries"][0]
    assert (e["actor"], e["subject"], e["record"], e["status"]) == ("coder@h.example", "encounter", "enc-nope", 404)
    assert set(e) == {"kind", "at", "prev", "hash", "actor", "method", "path", "subject", "record", "status"}
    assert c.get("/audit/access?record=other").json()["matched"] == 0
    p = access_log.log(tmp_path).path
    p.write_text(json.dumps({**json.loads(p.read_text().splitlines()[0]), "actor": "someone-else"}) + "\n")
    with pytest.raises(TamperedError):
        access_log.log(tmp_path).verify()
    assert c.get("/audit/access").status_code == 409
    api.ws.cache_clear()
