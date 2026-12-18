"""The Connections page: each line's state comes from this server's settings, a line never claims more than is built,
and the synthetic messages offered under "Try it" really are read by the document readers."""
from __future__ import annotations

from fastapi.testclient import TestClient

from codingict import api, connections, interop, market

SETTINGS = ("BACKEND_TOKEN", "BILLING_WEBHOOK_URL", "OUTBOX_SIGNING_SECRET", "SMTP_HOST", "ALERT_WEBHOOK_URL", "ALERT_TO",
            "CODINGICT_LLM_PROVIDER", "OPENROUTER_API_KEY", "EHR_FHIR_URL", "RCM_CLEARINGHOUSE", "DATABASE_URL")


def _bare(monkeypatch):
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)


def _by_id(o: dict) -> dict:
    return {x["id"]: x for x in o["coming_in"] + o["going_out"] + o["inside"]}


def test_a_bare_server_says_what_waits_for_a_setting_and_what_is_not_built(tmp_path, monkeypatch):
    _bare(monkeypatch)
    market.set_market(tmp_path, "IN", "admin@x.test")
    o = connections.overview(tmp_path)
    lines = _by_id(o)
    assert o["markets"] == ["IN"] and {x["state"] for x in lines.values()} <= set(connections.STATES)
    assert lines["documents_in"]["state"] == "needs_setup" and "No sending system has a key yet" in lines["documents_in"]["detail"]
    assert lines["documents_in"]["address"] == "POST /inbound/documents" and "MLLP" in lines["documents_in"]["detail"]
    assert lines["files_in"]["state"] == "ready" and lines["bank_statement"]["state"] == "ready"
    assert lines["api"]["state"] == "not_built"                      # a program cannot sign in; nothing here says it can
    assert lines["claims_out"]["state"] == "needs_setup" and "BILLING_WEBHOOK_URL" in lines["claims_out"]["detail"]
    assert lines["email"]["state"] == "needs_setup" and lines["alerts"]["state"] == "needs_setup"
    assert lines["ai"]["state"] == "needs_setup"
    assert lines["nhcx"]["state"] == "not_built" and lines["payment_out"]["state"] == "not_built"
    assert "clearinghouse_out" not in lines and "X12" not in lines["claim_files"]["standard"]     # India has no US lines
    assert sum(o["counts"].values()) == len(lines)
    assert "does not mean your system is connected" in o["note"]


def test_a_setting_moves_its_line_to_ready_and_no_value_is_returned(tmp_path, monkeypatch):
    _bare(monkeypatch)
    market.set_market(tmp_path, "IN", "admin@x.test")
    secrets = {"BACKEND_TOKEN": "tok-SECRET-1", "BILLING_WEBHOOK_URL": "https://claims.example/hook-SECRET-2",
               "OUTBOX_SIGNING_SECRET": "sign-SECRET-3", "SMTP_HOST": "mail.example-SECRET-4",
               "ALERT_WEBHOOK_URL": "https://chat.example/SECRET-5", "CODINGICT_LLM_PROVIDER": "openrouter",
               "OPENROUTER_API_KEY": "key-SECRET-6"}
    for k, v in secrets.items():
        monkeypatch.setenv(k, v)
    o = connections.overview(tmp_path)
    lines = _by_id(o)
    for line in ("claims_out", "email", "alerts", "ai"):
        assert lines[line]["state"] == "ready", line
    assert "not sent by themselves" in lines["claims_out"]["detail"]  # a person sends a claim; the page says so
    assert lines["api"]["state"] == "not_built" and lines["documents_in"]["state"] == "needs_setup"   # no setting gives a system a key
    assert "leaves this server" in lines["ai"]["detail"]              # an outside AI provider is said in plain words
    assert lines["nhcx"]["state"] == "not_built"                      # no setting makes an unbuilt thing ready
    assert "SECRET" not in str(o)
    monkeypatch.setenv("CODINGICT_LLM_PROVIDER", "ollama")
    assert "does not leave your servers" in _by_id(connections.overview(tmp_path))["ai"]["detail"]


def test_the_us_market_shows_the_clearinghouse_as_a_sandbox_never_as_connected(tmp_path, monkeypatch):
    _bare(monkeypatch)
    market.set_market(tmp_path, "US", "admin@x.test")
    lines = _by_id(connections.overview(tmp_path))
    assert lines["clearinghouse_out"]["state"] == "sandbox" and lines["clearinghouse_in"]["state"] == "sandbox"
    assert "Nothing reaches a real payer" in lines["clearinghouse_out"]["detail"]
    assert lines["ehr_out"]["state"] == "needs_setup" and "X12 837P" in lines["claim_files"]["standard"]
    assert "nhcx" not in lines and "bank_statement" not in lines
    monkeypatch.setenv("EHR_FHIR_URL", "https://ehr.example/fhir")
    assert _by_id(connections.overview(tmp_path))["ehr_out"]["state"] == "ready"
    market.set_market(tmp_path, "ALL", "admin@x.test")
    both = _by_id(connections.overview(tmp_path))
    assert {"nhcx", "clearinghouse_out", "bank_statement", "ehr_out"} <= set(both)


def test_claims_waiting_to_go_out_are_counted_from_the_outbox(tmp_path, monkeypatch):
    _bare(monkeypatch)
    from codingict.outbox.outbox import Outbox
    box = Outbox(tmp_path / "outbox.sqlite")
    box.enqueue({"encounter_id": "enc-1", "icd10": [{"code": "I10"}]}, "https://claims.example/hook", "human")
    line = _by_id(connections.overview(tmp_path))["claims_out"]
    assert line["counts"] == {"pending": 1} and "1 waiting to go out" in line["detail"]
    box.mark(box.list()[0]["id"], "acknowledged", 1.0, 200)
    assert "1 delivered" in _by_id(connections.overview(tmp_path))["claims_out"]["detail"]


def test_the_line_for_sending_systems_follows_the_keys_and_the_messages(tmp_path, monkeypatch):
    _bare(monkeypatch)
    from codingict.integrations import store_for
    s = store_for(str(tmp_path))
    made = s.create("Sunrise HIS", "admin@x.test")
    line = _by_id(connections.overview(tmp_path))["documents_in"]
    assert line["state"] == "ready" and "1 sending system holds a key" in line["detail"] and "No message has arrived yet" in line["detail"]
    assert made["key"] not in str(connections.overview(tmp_path))
    s.begin({"id": made["id"], "name": made["name"]}, b"MSH|1")
    s.create("Lakeview EMR", "admin@x.test")
    line = _by_id(connections.overview(tmp_path))["documents_in"]
    assert "2 sending systems hold a key" in line["detail"] and "1 message received so far" in line["detail"]
    for k in s.keys():
        s.revoke(k["id"], "admin@x.test")
    assert _by_id(connections.overview(tmp_path))["documents_in"]["state"] == "needs_setup"      # no key in use, no way in


def test_the_messages_offered_to_try_are_synthetic_and_the_readers_take_them(tmp_path):
    got = connections.samples()
    assert len(got) == 4 and {(s["market"], s["format"]) for s in got} == {("IN", "hl7v2"), ("IN", "fhir"), ("US", "hl7v2"), ("US", "fhir")}
    for s in got:
        assert s["synthetic"] and "SYNTHETIC DEMO NOTE" in s["text"]
        doc = interop.read(s["text"].encode(), s["format"])           # as the page sends it: with plain newlines
        assert doc.date_of_service == "2026-12-10" and "ASSESSMENT AND PLAN" in doc.note_text and len(doc.note_text) > 200
    payers = {s["market"]: interop.read(s["text"].encode()).payer for s in got if s["format"] == "hl7v2"}
    assert payers == {"IN": "Suraksha General Insurance (fictional)", "US": "Sandbox Health Plan (fictional)"}
    market.set_market(tmp_path, "IN", "admin@x.test")                 # a workspace is offered its own market's messages
    assert {s["market"] for s in connections.samples(tmp_path)} == {"IN"} and len(connections.samples(tmp_path)) == 2
    market.set_market(tmp_path, "US", "admin@x.test")
    assert [s["label"] for s in connections.samples(tmp_path)] == ["HL7 v2 message (MDM^T02) from an EHR", "FHIR R4 Composition from an EHR"]


def test_the_page_is_for_admins_and_reads_with_the_api(tmp_path, monkeypatch):
    _bare(monkeypatch)
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "BACKEND_TOKEN", None)
    api.ws.cache_clear()
    c = TestClient(api.app)
    o = c.get("/connections").json()
    assert {"coming_in", "going_out", "inside", "counts", "markets", "note"} <= set(o)
    s = c.get("/connections/samples").json()
    read = c.post("/interop/read", content=s[0]["text"].encode()).json()
    assert read["source_format"] == s[0]["format"] and read["note_text"]
    api.ws.cache_clear()
