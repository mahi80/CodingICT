"""The door other systems send documents through (POST /inbound/documents) and the keys that open it.

A key is shown once and kept only as a hash; it opens the door and nothing else; revoking it is immediate; the same
bytes sent twice are coded once; a key belongs to one workspace; and every message is recorded without its text.
Scans and files come through the same door at another address: test_inbound_files.py.
"""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codingict import api, connections, inbound_api, integrations, interop_api, market
from codingict.integrations import Integrations

S = Path(__file__).parent / "interop_samples"
MODELS = Path(__file__).resolve().parents[2] / "artifacts" / "models"
HL7 = (S / "mdm_t02.hl7").read_bytes()
REFUSED = {"detail": "missing or invalid integration key"}
CODE_DOCUMENT = interop_api.code_document


def _fake(doc, flow_id, actor):
    """Stands in for the coding flow where a test is about the door, not about coding."""
    _fake.calls.append((doc.source_format, flow_id, actor))
    return {"status": "coded", "payer": None, "payer_record": None, "notes": [],
            "encounter": {"encounter_id": f"enc-{len(_fake.calls):04d}", "status": "pending_review",
                          "result": {"codes": [{"code": "I10"}, {"code": "E11.9"}], "em": {"code": "99213"}}}}


@pytest.fixture
def door(tmp_path, monkeypatch):
    """A single-workspace server with no sign-in (local development), and a stand-in for the coding flow."""
    for name in ("MULTI_TENANT", "BACKEND_TOKEN", "INBOUND_PER_MINUTE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(interop_api, "code_document", _fake)
    _fake.calls = []
    api.ws.cache_clear(); integrations.store_for.cache_clear(); inbound_api._HITS.clear()
    yield TestClient(api.app)
    api.ws.cache_clear(); integrations.store_for.cache_clear(); inbound_api._HITS.clear()


def _key(c: TestClient, name: str = "Sunrise HIS (Mirth)", **kw) -> dict:
    r = c.post("/connections/keys", json={"name": name}, **kw)
    assert r.status_code == 200, r.text
    return r.json()


def _send(c: TestClient, key: str | None, body: bytes = HL7, **headers):
    return c.post("/inbound/documents", content=body, headers={**({"x-integration-key": key} if key else {}), **headers})


# --------------------------------------------------------------------------- keys
def test_a_key_is_shown_once_and_only_its_hash_is_kept(door, tmp_path):
    made = _key(door)
    workspace, kid, secret = integrations.parse(made["key"])
    assert workspace == "default" and made["id"] == kid and made["name"] == "Sunrise HIS (Mirth)" and made["active"]
    listed = door.get("/connections/keys").json()
    assert [k["id"] for k in listed["keys"]] == [kid] and listed["door"] == "/inbound/documents" and listed["file_door"] == "/inbound/files"
    assert secret not in str(listed) and "secret" not in str(listed) and "key" not in listed["keys"][0]
    if not Integrations(tmp_path).db.url:                       # the file itself holds no key either
        raw = sqlite3.connect(tmp_path / "integrations.sqlite").execute("SELECT * FROM integration_keys").fetchall()
        assert secret not in str(raw) and made["key"] not in str(raw)
    assert integrations.parse(made["key"].upper()) is None and integrations.parse("cik_default_x_y") is None
    assert integrations.parse(None) is None and integrations.parse(made["key"] + "0") is None


def test_names_are_checked_and_a_workspace_holds_a_limited_number_of_keys(door, monkeypatch):
    _key(door, "  Sunrise   HIS  ")
    assert door.get("/connections/keys").json()["keys"][0]["name"] == "Sunrise HIS"       # spaces tidied
    assert door.post("/connections/keys", json={"name": "sunrise his"}).status_code == 409   # in use, whatever the case
    for bad in ("ab", "x" * 61, "bell\x07inside"):
        assert door.post("/connections/keys", json={"name": bad}).status_code == 409, bad
    assert door.post("/connections/keys", json={}).status_code == 422
    monkeypatch.setattr(integrations, "MAX_ACTIVE", 2)
    second = _key(door, "Lakeview EMR")
    r = door.post("/connections/keys", json={"name": "A third system"})
    assert r.status_code == 409 and "revoke one" in r.json()["detail"]
    door.post(f"/connections/keys/{second['id']}/revoke")
    _key(door, "A third system")                                 # a revoked key no longer counts


def test_revoking_stops_a_key_at_once_and_is_recorded(door):
    made = _key(door)
    assert _send(door, made["key"]).status_code == 200
    r = door.post(f"/connections/keys/{made['id']}/revoke", headers={"x-user-email": "Asha@Demo.Example"})
    assert r.status_code == 200 and r.json()["active"] is False and r.json()["revoked_by"] == "asha@demo.example"
    again = _send(door, made["key"], HL7 + b"\rNTE|1||a new message")
    assert again.status_code == 401 and again.json() == REFUSED and len(_fake.calls) == 1
    assert door.post(f"/connections/keys/{made['id']}/revoke").status_code == 409            # already revoked
    assert door.post("/connections/keys/000000000000/revoke").status_code == 404


# --------------------------------------------------------------------------- the door
def test_the_door_stays_shut_without_a_key_that_this_workspace_made(door):
    made = _key(door)
    workspace, kid, secret = integrations.parse(made["key"])
    wrong_secret = f"cik_{workspace}_{kid}_{'0' * 48}"
    unknown_id = f"cik_{workspace}_{'0' * 12}_{secret}"
    other_workspace = f"cik_acme-com_{kid}_{secret}"
    for bad in (None, "", "Bearer " + made["key"], "not-a-key", wrong_secret, unknown_id, other_workspace):
        r = _send(door, bad)
        assert r.status_code == 401 and r.json() == REFUSED, bad       # one answer, whatever was wrong
    assert _fake.calls == [] and door.get("/connections/received").json()["messages"] == []


def test_a_document_is_read_coded_and_recorded_without_its_text(door):
    made = _key(door)
    r = _send(door, made["key"])
    j = r.json()
    assert r.status_code == 200 and j["status"] == "coded" and j["format"] == "hl7v2" and j["id"].startswith("in-")
    assert j["payer"] == "Synthetic Health Plan" and j["date_of_service"] and j["setting"] == "outpatient"
    assert j["encounter"] == {"encounter_id": "enc-0001", "status": "pending_review", "codes": ["I10", "E11.9"], "em": "99213"}
    assert "note_text" not in j and "sections" not in j and "hypertension" not in r.text.lower()
    assert _fake.calls == [("hl7v2", "autonomous-coding", "system:Sunrise HIS (Mirth)")]      # the workspace's flow, as the system
    log = door.get("/connections/received").json()
    row = log["messages"][0]
    assert log["keys_in_use"] == 1 and log["messages"] == [row] and log["messages_total"] == 1 and log["messages_last_day"] == 1
    assert row["id"] == j["id"] and row["source"] == "Sunrise HIS (Mirth)" and row["key_id"] == made["id"]
    assert row["status"] == "coded" and row["format"] == "hl7v2" and row["bytes"] == len(HL7) and len(row["sha256"]) == 64
    assert row["encounter_id"] == "enc-0001" and row["encounter_status"] == "pending_review" and row["source_ref"]
    assert "reply" not in row and "hypertension" not in str(log).lower()
    used = door.get("/connections/keys").json()["keys"][0]
    assert used["uses"] == 1 and used["last_used"]


def test_the_same_bytes_sent_twice_are_coded_once(door):
    first, other = _key(door), _key(door, "Lakeview EMR")
    a = _send(door, first["key"]).json()
    b = _send(door, first["key"])
    assert b.status_code == 200 and b.json() == {**a, "duplicate": True} and len(_fake.calls) == 1
    assert len(door.get("/connections/received").json()["messages"]) == 1
    c = _send(door, other["key"]).json()                       # another system sending the same bytes is its own message
    assert c["id"] != a["id"] and "duplicate" not in c and len(_fake.calls) == 2
    d = _send(door, first["key"], HL7 + b"\rNTE|1||amended").json()      # a changed document is a new message
    assert d["id"] not in (a["id"], c["id"]) and len(_fake.calls) == 3
    assert door.get("/connections/keys").json()["keys"][1]["uses"] == 2   # two messages; the repeat is not counted again


def test_what_cannot_be_read_is_refused_and_what_cannot_be_coded_goes_to_a_person(door, monkeypatch):
    monkeypatch.setattr(interop_api, "code_document", CODE_DOCUMENT)      # the real one: it decides who gets the document
    key = _key(door)["key"]
    r = _send(door, key, b"hello, this is not a document")
    assert r.status_code == 422 and r.json()["status"] == "rejected" and "not a FHIR" in r.json()["reason"]
    again = _send(door, key, b"hello, this is not a document")        # a refusal is not kept as the answer: it is read again
    assert again.status_code == 422 and again.json() == r.json() and "duplicate" not in again.json()
    assert len(door.get("/connections/received").json()["messages"]) == 1 and door.get("/connections/keys").json()["keys"][0]["uses"] == 1
    import shutil
    shutil.copytree(MODELS, api.ARTIFACTS / "models", dirs_exist_ok=True)      # this one goes through the real coding flow
    api.ws.cache_clear()
    person = _send(door, key, (S / "oru_ed.hl7").read_bytes())
    assert person.status_code == 200 and person.json()["status"] == "route_to_person"
    assert "does not code emergency visits" in person.json()["reason"]           # it waits for a coder in the documents queue
    assert person.json()["encounter"]["status"] == "pending_review"
    assert _send(door, key, b"   \r\n").status_code == 422 and _send(door, key, b"x" * 2_000_001).status_code == 413
    assert door.post("/inbound/documents?format=pdf", content=HL7, headers={"x-integration-key": key}).status_code == 422
    assert [m["status"] for m in door.get("/connections/received").json()["messages"]] == ["route_to_person", "rejected"]
    assert _fake.calls == []


def test_a_message_that_failed_is_done_again_when_it_is_resent(door, monkeypatch):
    key = _key(door)["key"]

    def boom(doc, flow_id, actor):
        raise RuntimeError("secret detail that must not reach the sender")
    monkeypatch.setattr(interop_api, "code_document", boom)
    r = _send(door, key)
    assert r.status_code == 500 and r.json()["status"] == "failed" and "secret detail" not in r.text
    row = door.get("/connections/received").json()["messages"][0]
    assert row["status"] == "failed" and "RuntimeError" in row["reason"] and "secret detail" not in row["reason"]
    # The admin sees which error it was. The system that sent the message is told what to do, as it was when it sent it.
    told = _read(door, key, "/" + r.json()["id"]).json()
    assert told["status"] == "failed" and told["reason"] == inbound_api.FAILED
    assert "RuntimeError" not in str(told) and "RuntimeError" not in _read(door, key).text and inbound_api.FAILED in _read(door, key).text
    monkeypatch.setattr(interop_api, "code_document", _fake)
    ok = _send(door, key)
    assert ok.status_code == 200 and ok.json()["status"] == "coded" and "duplicate" not in ok.json()
    assert ok.json()["id"] == r.json()["id"] and len(door.get("/connections/received").json()["messages"]) == 1

    from fastapi import HTTPException

    def no_flow(doc, flow_id, actor):
        raise HTTPException(404, "flow autonomous-coding not found")
    monkeypatch.setattr(interop_api, "code_document", no_flow)
    down = _send(door, key, HL7 + b"\rNTE|1||another")
    assert down.status_code == 503 and "send it again later" in down.json()["reason"]


def test_a_message_cut_short_is_taken_over_only_after_a_while(tmp_path):
    s = Integrations(tmp_path)
    made = s.create("Sunrise HIS", "admin@x.test", now=1000.0)
    key = s.check(*integrations.parse(made["key"])[1:])
    row, mine = s.begin(key, b"MSH|a", now=2000.0)
    assert mine and row["status"] == "received" and row["reply"] is None
    again, mine = s.begin(key, b"MSH|a", now=2000.0 + integrations.STALE_SECONDS - 1)
    assert not mine and again["id"] == row["id"] and again["reply"] is None        # still being worked on: the sender waits
    later, mine = s.begin(key, b"MSH|a", now=2000.0 + integrations.STALE_SECONDS + 1)
    assert mine and later["id"] == row["id"]                                       # cut short: done again, same record
    s.finish(row["id"], "coded", {"id": row["id"], "status": "coded", "format": "hl7v2"})
    done, mine = s.begin(key, b"MSH|a", now=99999.0)
    assert not mine and done["reply"]["status"] == "coded" and s.summary(now=99999.0)["messages_total"] == 1


def test_a_sender_still_at_work_is_asked_to_wait(door, monkeypatch):
    key = _key(door)["key"]
    s = inbound_api.store()
    s.begin(s.check(*integrations.parse(key)[1:]), HL7)           # the first copy is still being worked on
    r = _send(door, key)
    assert r.status_code == 409 and r.headers["retry-after"] == "30" and _fake.calls == []


def test_a_key_may_send_only_so_many_messages_a_minute(door, monkeypatch):
    monkeypatch.setenv("INBOUND_PER_MINUTE", "3")
    key = _key(door)["key"]
    codes = [_send(door, key, HL7 + f"\rNTE|1||{i}".encode()).status_code for i in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    r = _send(door, key, HL7 + b"\rNTE|1||last")
    assert r.status_code == 429 and 1 <= int(r.headers["retry-after"]) <= 60 and len(_fake.calls) == 3
    assert door.get("/connections/keys").json()["per_minute"] == 3


# --------------------------------------------------------------------------- with sign-in on
@pytest.fixture
def signed(door, tmp_path, monkeypatch):
    """The same server as production runs it: a shared token between web and API, and people with roles."""
    monkeypatch.setattr(api, "BACKEND_TOKEN", "tok")
    monkeypatch.setenv("ADMIN_EMAILS", "admin@x.test")
    monkeypatch.setenv("APPROVED_EMAILS", "coder@x.test")
    api.users.cache_clear()
    for who in ("admin@x.test", "coder@x.test"):
        assert door.post("/auth/users/login", json={"email": who, "email_verified": True},
                         headers={"x-backend-token": "tok"}).status_code == 200
    yield door
    api.users.cache_clear()


def test_a_key_opens_the_door_and_nothing_else(signed):
    web = {"x-backend-token": "tok"}
    admin, coder = {**web, "x-user-email": "admin@x.test"}, {**web, "x-user-email": "coder@x.test"}
    assert signed.post("/connections/keys", json={"name": "Sunrise HIS"}, headers=coder).status_code == 403
    assert signed.get("/connections/keys", headers=coder).status_code == 403
    assert signed.get("/connections/received", headers=coder).status_code == 403
    key = _key(signed, headers=admin)
    assert key["created_by"] == "admin@x.test"
    assert signed.post(f"/connections/keys/{key['id']}/revoke", headers=coder).status_code == 403
    assert _send(signed, key["key"]).status_code == 401                       # not through the web service: no way in
    r = _send(signed, key["key"], **web)                                      # as the web service passes it on: no person
    assert r.status_code == 200 and r.json()["status"] == "coded"
    for method, path in (("get", "/encounters"), ("get", "/connections/keys"), ("get", "/flows"), ("post", "/interop/code"),
                         ("post", "/connections/keys"), ("get", "/connections/received"), ("post", "/ingest/document")):
        r = getattr(signed, method)(path, headers={**web, "x-integration-key": key["key"]})
        assert r.status_code == 403, (path, r.status_code)                    # a key is not a person


# --------------------------------------------------------------------------- one workspace per key
def test_a_key_belongs_to_one_workspace(door, tmp_path, monkeypatch):
    monkeypatch.setenv("MULTI_TENANT", "1")
    monkeypatch.setattr(api, "DEFAULT_MODEL", "test")
    (tmp_path / "models").mkdir()
    api.ws.cache_clear()
    alpha, beta = {"x-user-email": "admin@alpha.com"}, {"x-user-email": "admin@beta.com"}
    made = _key(door, headers=alpha)
    workspace, kid, secret = integrations.parse(made["key"])
    assert workspace == "alpha-com" and _key(door, "Beta HIS", headers=beta)["key"].startswith("cik_beta-com_")
    assert [k["name"] for k in door.get("/connections/keys", headers=beta).json()["keys"]] == ["Beta HIS"]

    ok = _send(door, made["key"])                                             # no email: the key names the workspace
    assert ok.status_code == 200 and ok.json()["status"] == "coded"
    assert len(door.get("/connections/received", headers=alpha).json()["messages"]) == 1
    assert door.get("/connections/received", headers=beta).json()["messages"] == []       # and nobody else's

    before = sorted(p.name for p in (tmp_path / "tenants").iterdir())
    for bad in (f"cik_beta-com_{kid}_{secret}",                               # alpha's key presented as beta's
                f"cik_ghost-org_{kid}_{secret}",                              # a workspace that does not exist
                f"cik_default_{kid}_{secret}"):                               # the shared workspace is not in use here
        r = _send(door, bad)
        assert r.status_code == 401 and r.json() == REFUSED, bad
    assert sorted(p.name for p in (tmp_path / "tenants").iterdir()) == before             # no workspace was made for a name in a key
    assert len(_fake.calls) == 1


# --------------------------------------------------------------------------- end to end, with the real flow
def test_a_real_message_goes_through_the_coding_flow_as_the_sending_system(tmp_path, monkeypatch):
    for name in ("MULTI_TENANT", "BACKEND_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    shutil.copytree(MODELS, tmp_path / "models")
    market.set_market(tmp_path, "IN", "admin@x.test")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    api.ws.cache_clear(); integrations.store_for.cache_clear(); inbound_api._HITS.clear()
    try:
        c = TestClient(api.app)
        assert connections.overview(tmp_path)["coming_in"][0]["state"] == "needs_setup"   # no system has a key yet
        assert "once it has a key" in connections.overview(tmp_path)["coming_in"][1]["detail"]
        key = _key(c, "Sunrise HIS (fictional)")["key"]
        sample = next(s for s in connections.samples(tmp_path) if s["format"] == "hl7v2")
        r = c.post("/inbound/documents", content=sample["text"].encode(), headers={"x-integration-key": key})
        j = r.json()
        assert r.status_code == 200 and j["status"] == "coded" and j["payer"] == "Suraksha General Insurance (fictional)"
        eid = j["encounter"]["encounter_id"]
        assert j["encounter"]["codes"] and j["encounter"]["status"] in {"finalized", "pending_review"}
        audit = c.get(f"/encounters/{eid}/audit").json()
        assert audit[0]["event_type"] == "EncounterReceived" and audit[0]["actor"] == "system:Sunrise HIS (fictional)"
        assert c.get(f"/encounters/{eid}").json()["status"] == j["encounter"]["status"]
        line = connections.overview(tmp_path)["coming_in"][0]
        assert line["id"] == "documents_in" and line["state"] == "ready" and "1 message received" in line["detail"]
        assert line["door"]["keys_in_use"] == 1 and line["address"] == "POST /inbound/documents"
        files = connections.overview(tmp_path)["coming_in"][1]
        assert files["id"] == "files_in" and files["address"] == "POST /inbound/files" and "posts them with its key" in files["detail"]
        assert c.post("/inbound/documents", content=sample["text"].encode(), headers={"x-integration-key": key}).json()["duplicate"] is True
        assert len([e for e in c.get("/encounters?limit=50").json()["items"]]) == 1          # coded once
    finally:
        api.ws.cache_clear(); integrations.store_for.cache_clear(); inbound_api._HITS.clear()


# --------------------------------------------------------------------------- reading results back
def _read(c: TestClient, key: str | None, path: str = "", **headers):
    return c.get("/inbound/messages" + path, headers={**({"x-integration-key": key} if key else {}), **headers})


def test_a_key_reads_back_what_became_of_its_own_messages_and_no_others(door):
    mine, other = _key(door)["key"], _key(door, "Lab system")["key"]
    first = _send(door, mine).json()
    second = _send(door, mine, HL7.replace(b"MSG0001", b"MSG0002")).json()
    theirs = _send(door, other, HL7.replace(b"MSG0001", b"MSG0003")).json()
    listed = _read(door, mine).json()["messages"]
    assert [m["id"] for m in listed] == [second["id"], first["id"]]                       # newest first, only its own
    assert listed[1]["source_ref"] == "MSG0001" and listed[1]["status"] == "coded" and listed[1]["bytes"] == len(HL7)
    assert set(listed[0]) == {*inbound_api.PUBLIC, "encounter_id"}                         # no key id, no reply, no name
    assert [m["id"] for m in _read(door, mine, "?limit=1").json()["messages"]] == [second["id"]]
    assert [m["id"] for m in _read(door, mine, f"?before={listed[0]['received']}").json()["messages"]] == [first["id"]]
    assert [m["id"] for m in _read(door, other).json()["messages"]] == [theirs["id"]]
    one = _read(door, mine, "/" + first["id"])
    assert one.status_code == 200 and one.json()["id"] == first["id"] and one.json()["encounter"]["finalized"] is False
    assert "claim" not in one.json() and "reply" not in one.json() and "hypertension" not in one.text.lower()
    gone = _read(door, mine, "/" + theirs["id"])                                           # another key's message
    never = _read(door, mine, "/in-0000000000000000")
    assert gone.status_code == never.status_code == 404 and gone.json() == never.json()   # told apart by nothing
    for bad in ("/enc-0001", "/in-XYZ", "/in-0000000000000000'--"):
        assert _read(door, mine, bad).status_code == 404
    assert _read(door, None).status_code == 401 and _read(door, mine[:-1] + ("0" if mine[-1] != "0" else "1")).status_code == 401
    assert _read(door, None, "/" + first["id"]).status_code == 401
    kid = integrations.parse(mine)[1]
    door.post(f"/connections/keys/{kid}/revoke")
    assert _read(door, mine).status_code == 401 and _read(door, mine, "/" + first["id"]).status_code == 401
    assert door.post("/inbound/messages", headers={"x-integration-key": other}).status_code == 405   # reading only


def test_the_result_follows_the_encounter_and_gives_codes_only_from_a_final_claim(door, tmp_path, monkeypatch):
    shutil.copytree(Path(__file__).resolve().parents[2] / "artifacts" / "models", tmp_path / "models")
    market.set_market(tmp_path, "US", "admin@x.test")
    api.ws.cache_clear()
    monkeypatch.setattr(interop_api, "code_document", CODE_DOCUMENT)                       # the real flow
    key = _key(door)["key"]
    sent = _send(door, key).json()
    assert sent["status"] == "coded"
    eid = sent["encounter"]["encounter_id"]
    before = _read(door, key, "/" + sent["id"]).json()
    view = door.get(f"/encounters/{eid}").json()
    assert before["encounter"] == {"encounter_id": eid, "status": view["status"], "finalized": bool(view.get("claim"))}
    if not view.get("claim"):                                                              # waits for a coder: no codes yet
        assert "claim" not in before
        done = door.post(f"/encounters/{eid}/review", json={"action": "edit", "codes": ["E11.9"], "em": "99212",
                                                            "reason": "model_error", "note": "checked"})
        assert done.status_code == 200, done.text
        view = door.get(f"/encounters/{eid}").json()
    after = _read(door, key, "/" + sent["id"]).json()
    assert view["status"] == "finalized" and after["encounter"] == {"encounter_id": eid, "status": "finalized", "finalized": True}
    assert after["claim"]["icd10"] == [c["code"] for c in view["claim"]["icd10"]] and after["claim"]["em"] == view["claim"]["em"]["code"]
    assert set(after["claim"]) == {"icd10", "em", "source", "finalized_at"}                # no note, no reviewer's words
    assert "checked" not in str(after) and "Assessment" not in str(after) and "text" not in after
    assert _read(door, key).json()["messages"][0]["status"] == "coded"                     # the list: as it was on arrival


def test_giving_a_system_the_final_codes_is_written_to_the_read_access_log_once(door, tmp_path, monkeypatch):
    """Who saw which patient's data covers systems too. A system that keeps asking does not fill the log."""
    shutil.copytree(Path(__file__).resolve().parents[2] / "artifacts" / "models", tmp_path / "models")
    market.set_market(tmp_path, "US", "admin@x.test")
    api.ws.cache_clear()
    inbound_api._TOLD.clear()
    monkeypatch.setattr(interop_api, "code_document", CODE_DOCUMENT)                       # the real flow
    key, other = _key(door, "Ward EHR")["key"], _key(door, "Lab system")["key"]
    sent = _send(door, key).json()
    eid = sent["encounter"]["encounter_id"]

    def by_systems() -> list[dict]:
        log = door.get("/audit/access").json()
        assert log["chain"]["ok"]
        return [e for e in log["entries"] if e["actor"].startswith("system:")]

    if not door.get(f"/encounters/{eid}").json().get("claim"):
        assert _read(door, key, "/" + sent["id"]).status_code == 200 and by_systems() == []      # no codes given yet
        assert door.post(f"/encounters/{eid}/review", json={"action": "edit", "codes": ["E11.9"], "em": "99212",
                                                            "reason": "model_error", "note": "checked"}).status_code == 200
    assert _read(door, other, "/" + sent["id"]).status_code == 404 and by_systems() == []        # not its message: nothing shown
    assert _read(door, key).status_code == 200 and by_systems() == []                            # the list carries no codes
    for _ in range(3):
        assert "claim" in _read(door, key, "/" + sent["id"]).json()
    (entry,) = by_systems()
    assert (entry["actor"], entry["subject"], entry["record"], entry["status"]) == ("system:ward ehr", "encounter", eid, 200)
    assert entry["path"] == f"/inbound/messages/{sent['id']}" and entry["method"] == "GET"
    assert door.get(f"/audit/access?record={eid}").json()["matched"] >= 2                        # beside the people who read it
    inbound_api._TOLD.clear()                                                                    # the server restarted
    assert "claim" in _read(door, key, "/" + sent["id"]).json() and len(by_systems()) == 2


def test_reading_counts_towards_the_same_pace_and_a_key_is_still_not_a_person(signed, monkeypatch):
    web = {"x-backend-token": "tok"}
    key = _key(signed, headers={**web, "x-user-email": "admin@x.test"})["key"]
    sent = _send(signed, key, **web).json()
    assert _read(signed, key).status_code == 401                                           # not through the web service
    assert _read(signed, key, "/" + sent["id"], **web).status_code == 200
    assert signed.get(f"/encounters/{sent['encounter']['encounter_id']}", headers={**web, "x-integration-key": key}).status_code == 403
    monkeypatch.setenv("INBOUND_PER_MINUTE", "3")
    inbound_api._HITS.clear()
    assert [_read(signed, key, **web).status_code for _ in range(4)] == [200, 200, 200, 429]
    assert _send(signed, key, HL7.replace(b"MSG0001", b"MSG0007"), **web).status_code == 429   # one pace for both


# --------------------------------------------------------------------------- the key alone, before a body is read
def _ask(c: TestClient, key: str | None):
    return c.get("/inbound/key", headers={"x-integration-key": key} if key else {})


def test_the_web_service_can_ask_about_a_key_before_it_reads_a_body(door, monkeypatch):
    """The web service reads a file of up to 12 MB before it passes it on. It asks here first, so that a caller
    whose key is only shaped like one is refused before anything is read (task list item 97)."""
    made = _key(door)
    key = made["key"]
    known = _ask(door, key)
    assert known.status_code == 204 and known.content == b""
    wrong_secret = key[:-1] + ("1" if key[-1] == "0" else "0")
    for bad in (None, "nonsense", wrong_secret, key.replace("cik_default_", "cik_other_"), key.upper()):
        refused = _ask(door, bad)
        assert refused.status_code == 401 and refused.json() == {"detail": REFUSED["detail"]}, bad
    # Asking is not sending: nothing is recorded as received, the key is not counted as used, and the pace of 60 a
    # minute is not spent on it.
    monkeypatch.setenv("INBOUND_PER_MINUTE", "2")
    assert [_ask(door, key).status_code for _ in range(6)] == [204] * 6
    assert door.get("/connections/received").json()["messages"] == []
    listed = door.get("/connections/keys").json()["keys"][0]
    assert listed["uses"] == 0 and listed["last_used"] is None
    assert [_send(door, key, HL7 + b"\r" * n).status_code for n in range(3)] == [200, 200, 429]
    # A revoked key is refused here as everywhere.
    assert door.post(f"/connections/keys/{made['id']}/revoke").status_code == 200
    assert _ask(door, key).status_code == 401


def test_asking_about_a_key_is_only_for_the_web_service(signed):
    """With sign-in on, the API answers nobody without the web service's own token, and a person's sign-in is no
    key: the question is not a way for anyone outside to try keys."""
    web = {"x-backend-token": "tok"}
    admin, coder = {**web, "x-user-email": "admin@x.test"}, {**web, "x-user-email": "coder@x.test"}
    key = _key(signed, headers=admin)["key"]
    assert signed.get("/inbound/key", headers={"x-integration-key": key}).status_code == 401         # no backend token
    assert signed.get("/inbound/key", headers={**web, "x-integration-key": key}).status_code == 204
    assert signed.get("/inbound/key", headers=coder).status_code == 401                               # a person, no key
    assert signed.get("/inbound/key", headers=admin).status_code == 401
