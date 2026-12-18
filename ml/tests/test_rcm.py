import copy

import pytest

from codingict.rcm import carc, responses, sandbox, x12
from codingict.rcm.adapters import SandboxAdapter
from codingict.rcm.claims import RcmError, UsClaims
from codingict.rcm_api import SYNTHETIC

ENC = {"encounter_id": "enc-demo", "icd10": [{"code": "E11.9"}, {"code": "I10"}], "em": {"code": "99214"}, "source": "coder"}


def data(**kw):
    d = copy.deepcopy({k: v for k, v in SYNTHETIC.items()})
    d["service_date"] = "2026-12-01"
    d.update(kw)
    return d


@pytest.fixture()
def s(tmp_path):
    return UsClaims(tmp_path / "us.sqlite")


def test_npi_check_digit_and_validation():
    assert x12.npi_valid("1234567893") and not x12.npi_valid("1234567890")
    bad = data(); bad["billing_provider"]["npi"] = "1234567890"; bad["lines"] = []; bad["diagnoses"] = []
    issues = x12.validate(bad)
    assert any("NPI" in i for i in issues) and any("diagnosis" in i for i in issues) and any("service line" in i for i in issues)


def test_837p_structure(s):
    c = s.create("coder@x", data(), ENC)
    assert c["state"] == "ready" and c["lines"][0]["code"] == "99214" and c["diagnoses"] == ["E11.9", "I10"]
    text = x12.build(c, 7)
    segs = x12.segments(text)
    assert len(text.split("~")[0]) == 105                              # ISA is fixed width
    tags = [g[0] for g in segs]
    assert tags[:3] == ["ISA", "GS", "ST"] and tags[-3:] == ["SE", "GE", "IEA"]
    se = next(g for g in segs if g[0] == "SE")
    st_i, se_i = tags.index("ST"), tags.index("SE")
    assert int(se[1]) == se_i - st_i + 1                                # SE counts its own transaction set
    assert any(g[0] == "HI" and g[1] == "ABK:E119" and g[2] == "ABF:I10" for g in segs)
    assert any(g[0] == "CLM" and g[2] == "150.00" and g[5] == "11:B:1" for g in segs)
    assert any(g[0] == "NM1" and g[1] == "85" and g[-1] == "1234567893" for g in segs)


def test_full_cycle_paid_with_sandbox(s):
    c = s.create("coder@x", data(), ENC, audit={"encounter_id": "enc-demo", "codes": ["E11.9", "I10"]})
    c = s.submit(c["id"], "biller@x")
    assert c["state"] == "submitted" and len(s.outbox("queued")) == 1 and c["audit"]["bundle_sha256"]
    out = s.dispatch(SandboxAdapter(s))
    assert out["sent"] == 1
    c = s.get(c["id"])
    assert c["state"] == "paid" and c["paid"] > 0 and c["payer_claim_number"].startswith("SBX")
    kinds = [e["kind"] for e in c["events"]]
    assert kinds[-3:] == ["Ack999", "Ack277CA", "Remittance835"]
    assert {f["kind"] for f in c["files"]} == {"837P", "999", "277CA", "835"}
    assert s.dispatch(SandboxAdapter(s))["sent"] == 0                     # nothing resent
    m = s.metrics()
    assert m["clean_claim_rate_pct"] == 100.0 and m["denial_rate_pct"] == 0.0 and m["collection_pct"] < 100


@pytest.mark.parametrize("scenario,state,category", [
    ("denied_coding", "denied", "coding"), ("denied_auth", "denied", "authorization"),
    ("denied_necessity", "denied", "medical_necessity"), ("deductible", "paid", None),
    ("rejected_999", "rejected_999", "file"), ("rejected_277", "rejected_277", "front_end")])
def test_scenarios(s, scenario, state, category):
    c = s.create("coder@x", data(sandbox_scenario=scenario), ENC)
    s.submit(c["id"], "biller@x")
    s.dispatch(SandboxAdapter(s))
    c = s.get(c["id"])
    assert c["state"] == state
    if category:
        assert c["work"][0]["category"] == category


def test_bundled_line_is_partial_payment(s):
    d = data(sandbox_scenario="bundled")
    d["lines"] = [{"code": "99214", "charge": 150.0, "pointers": [1, 2]}, {"code": "93000", "charge": 60.0, "pointers": [2]}]
    c = s.create("coder@x", d, ENC)
    s.submit(c["id"], "b@x"); s.dispatch(SandboxAdapter(s))
    c = s.get(c["id"])
    assert c["state"] == "partially_paid" and c["work"][0]["category"] == "bundled"


def test_denial_then_corrected_claim_frequency_7(s):
    c = s.create("coder@x", data(sandbox_scenario="denied_coding"), ENC)
    s.submit(c["id"], "b@x"); s.dispatch(SandboxAdapter(s))
    with pytest.raises(RcmError):
        s.corrected_claim(c["id"], "coder@x", {}, "")
    new = s.corrected_claim(c["id"], "coder@x", {"diagnoses": ["I10", "E11.9"], "sandbox_scenario": "paid"}, "diagnosis order corrected")
    assert new["frequency"] == "7" and new["original_payer_claim_number"] and new["replaces"] == c["id"]
    assert s.get(c["id"])["state"] == "corrected"
    text = x12.build(new, 99)
    assert "REF*F8*" in text and ":B:7*" in text
    s.submit(new["id"], "b@x"); s.dispatch(SandboxAdapter(s))
    assert s.get(new["id"])["state"] == "paid"


def test_appeal_packet_and_write_off_needs_second_person(s):
    c = s.create("coder@x", data(sandbox_scenario="denied_necessity"), ENC)
    s.submit(c["id"], "b@x"); s.dispatch(SandboxAdapter(s))
    p = s.appeal_packet(c["id"], [{"code": "E11.9", "text": "A1c 9.2 on metformin, insulin started"}])
    assert "CO-50" in p["text"] and "A1c 9.2" in p["text"]
    a = s.appeal(c["id"], "ar@x", p["text"])
    assert a["state"] == "appealed"
    asked = s.close(a["id"], "ar@x", "written_off", "appeal lost")
    assert asked["state"] == "appealed" and asked["write_off_request"]["by"] == "ar@x"   # a request, not a write-off
    assert s.list()[0]["write_off_requested"] is True
    with pytest.raises(RcmError, match="cannot approve"):
        s.approve_write_off(a["id"], "AR@x")                                # the same person, however it is typed
    with pytest.raises(RcmError, match="waiting for approval"):
        s.close(a["id"], "lead@x", "closed", "closing instead")           # the open request is settled first
    done = s.approve_write_off(a["id"], "lead@x")
    assert done["state"] == "written_off" and "write_off_request" not in done
    assert done["closure"]["by"] == "ar@x" and done["closure"]["approver"] == "lead@x"
    assert [e["kind"] for e in done["events"]][-2:] == ["WriteOffRequested", "Closed"]
    with pytest.raises(RcmError, match="no write-off"):
        s.approve_write_off(a["id"], "lead@x")


def test_write_off_request_can_be_rejected_and_goes_stale_when_the_claim_changes(s):
    c = s.create("coder@x", data(sandbox_scenario="denied_necessity"), ENC)
    s.submit(c["id"], "b@x"); s.dispatch(SandboxAdapter(s))
    s.close(c["id"], "ar@x", "written_off", "not worth an appeal")
    with pytest.raises(RcmError, match="reason"):
        s.reject_write_off(c["id"], "lead@x", " ")
    back = s.reject_write_off(c["id"], "lead@x", "appeal it first")
    assert back["state"] == "denied" and "write_off_request" not in back
    assert back["events"][-1]["kind"] == "WriteOffRejected" and back["events"][-1]["requested_by"] == "ar@x"
    s.close(c["id"], "ar@x", "written_off", "still not worth it")
    p = s.appeal_packet(c["id"], [{"code": "E11.9", "text": "A1c 9.2 on metformin, insulin started"}])
    s.appeal(c["id"], "ar@x", p["text"])                                    # the claim moved on after the request
    with pytest.raises(RcmError, match="changed since the request"):
        s.approve_write_off(c["id"], "lead@x")


def test_unknown_send_outcome_is_not_resent(s):
    class Silent:
        def send(self, text):
            raise TimeoutError("no answer")
    c = s.create("coder@x", data(), ENC)
    s.submit(c["id"], "b@x")
    assert s.dispatch(Silent())["unknown"] == 1
    assert s.dispatch(SandboxAdapter(s))["sent"] == 0
    m = s.outbox("unknown")[0]
    s.resolve_send(m["id"], "ops@x", "requeue", "clearinghouse portal shows nothing received")
    assert s.dispatch(SandboxAdapter(s))["sent"] == 1


def test_timely_filing_and_unmatched_remittance(s):
    old = s.create("coder@x", data(service_date="2025-01-02"), ENC)
    assert old["timely_filing"]["status"] == "expired"
    with pytest.raises(RcmError):
        s.submit(old["id"], "b@x")
    stray = sandbox.respond(x12.build(s.create("c@x", data(), ENC), 5).replace("CI00000002", "NOPE0001"), "paid", 50, "X1")
    r = s.receive(stray["835"], "b@x")
    assert r["applied"] == [] and r["unmatched"][0]["pcn"] == "NOPE0001"


def test_carc_groups():
    assert carc.explain("CO", "45")["needs_work"] is False
    assert carc.explain("CO", "197")["category"] == "authorization"
    assert carc.explain("PR", "1")["category"] == "patient"
    assert carc.explain("OA", "999")["category"] == "other"
    assert responses.kind_of(sandbox.respond(x12.build(UsClaims.__new__(UsClaims) and {
        **data(), "diagnoses": ["E11.9"], "lines": [{"code": "99213", "charge": 90.0}], "patient_control_number": "P1"}, 3),
        "paid", 10, "X")["835"]) == "835"


def test_api_round_trip(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from codingict import api, rcm_api
    monkeypatch.setattr(api, "ws", lambda *a, **k: SimpleNamespace(root=tmp_path, view=lambda e: None))
    rcm_api._store.cache_clear()
    cl = TestClient(api.app)
    syn = cl.get("/rcm/synthetic-details").json()
    body = {k: syn[k] for k in ("billing_provider", "subscriber", "payer", "place_of_service", "claim_filing_code")}
    body.update(service_date="2026-12-01", diagnoses=["J06.9"], lines=[{"code": "99213", "charge": 95.0, "pointers": [1]}])
    c = cl.post("/rcm/claims", json=body).json()
    assert c["state"] == "ready", c
    r = cl.post(f"/rcm/claims/{c['id']}/submit", json={"sandbox_scenario": "denied_auth"}).json()
    assert r["state"] == "denied" and r["dispatch"]["sent"] == 1
    pk = cl.get(f"/rcm/claims/{c['id']}/appeal-packet").json()
    assert "CO-197" in pk["text"]
    f = cl.get(f"/rcm/files/{r['files'][0]['id']}").json()
    assert f["text"].startswith("ISA")
    assert cl.get("/rcm/metrics").json()["denial_rate_pct"] == 100.0
    assert cl.post("/rcm/claims", json={**body, "diagnoses": None}).status_code == 422
    rcm_api._store.cache_clear()


def test_eligibility_271_reading(s):
    d = data()
    r = s.check_eligibility("biller@x", d["billing_provider"], d["subscriber"], d["payer"], "2026-12-01", "active")
    assert r["status"] == "active" and r["plan"] == "SANDBOX PPO GOLD"
    kinds = {b["kind"] for b in r["benefits"]}
    assert {"deductible", "co-payment", "co-insurance"} <= kinds
    assert any(b["kind"] == "co-payment" and b["amount"] == 25.0 for b in r["benefits"])
    assert r["request"].count("~") > 10 and "EQ*30" in r["request"]
    assert s.check_eligibility("b@x", d["billing_provider"], d["subscriber"], d["payer"], scenario="inactive")["status"] == "inactive"
    nf = s.check_eligibility("b@x", d["billing_provider"], d["subscriber"], d["payer"], scenario="not_found")
    assert nf["status"] == "unknown" and nf["errors"][0]["code"] == "75"


def test_silent_claims_and_status_inquiry(s):
    class Quiet:
        def send(self, text):
            return []                                                   # accepted for delivery, answers come later
    c = s.create("coder@x", data(), ENC)
    s.submit(c["id"], "b@x"); s.dispatch(Quiet())
    assert s.silent(30) == []
    base = s.now()
    s.now = lambda: base + 31 * 86400
    assert s.silent(30)[0]["id"] == c["id"]
    c = s.status_inquiry(c["id"], "ar@x", "pending")
    assert c["last_status"]["statuses"][0]["group"] == "pending" and {"276", "277"} <= {f["kind"] for f in c["files"]}
    c = s.status_inquiry(c["id"], "ar@x", "paid")
    assert c["last_status"]["statuses"][0]["category"] == "F1" and c["last_status"]["statuses"][0]["paid"] > 0


def test_fhir_writeback_bundle_and_queue(s):
    from codingict.rcm import fhir
    c = s.create("coder@x", data(), ENC)
    b = fhir.bundle(c)
    types = [e["resource"]["resourceType"] for e in b["entry"]]
    assert b["type"] == "transaction" and types == ["Patient", "Organization", "Organization", "Coverage", "Claim"]
    claim = b["entry"][-1]["resource"]
    assert claim["diagnosis"][0]["diagnosisCodeableConcept"]["coding"][0]["code"] == "E11.9"
    assert claim["item"][0]["net"]["value"] == 150.0 and claim["total"]["value"] == 150.0
    c = s.writeback(c["id"], "biller@x")
    q = [m for m in s.outbox("queued") if m["kind"] == "ehr_fhir"]
    assert len(q) == 1 and "FHIR" in {f["kind"] for f in c["files"]}
    s.writeback(c["id"], "biller@x")
    assert len([m for m in s.outbox() if m["kind"] == "ehr_fhir"]) == 1          # same bundle queued once
    assert s.dispatch(None)["skipped"] == 1                                        # no EHR adapter: waits
    sent = []

    class Ehr:
        def send(self, text):
            sent.append(text)
            return []
    assert s.dispatch(None, ehr=Ehr())["sent"] == 1 and '"Claim"' in sent[0]


def test_the_same_835_received_twice_is_applied_once(s):
    c = s.create("coder@x", data(sandbox_scenario="paid"), ENC)
    s.submit(c["id"], "b@x"); s.dispatch(SandboxAdapter(s))
    paid = s.get(c["id"])["paid"]
    assert paid > 0
    era = next(f for f in s.get(c["id"])["files"] if f["kind"] == "835")
    again = s.receive(s.file_text(era["id"]), "b@x")
    assert again["duplicate"] is True and s.get(c["id"])["paid"] == paid
    assert sum(1 for e in s.get(c["id"])["events"] if e["kind"] == "Remittance835") == 1
