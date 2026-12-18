"""Item 70: versioned readings, recorded corrections (before, after, reviewer), retention and erasure."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from codingict import api
from codingict.ingest.extractions import ExtractionError, ExtractionStore

NOTE = b"Patient: Synthetic Person\nHospital ID: DEMO12345\nAssessment: type 2 diabetes. Totl charges 1200"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.delenv("CODINGICT_EXTRACTION_RETENTION_DAYS", raising=False)
    (tmp_path / "models").mkdir()
    api.ws.cache_clear()
    yield TestClient(api.app), tmp_path
    api.ws.cache_clear()


H = {"x-user-email": "coder@a.example"}


def test_upload_stores_version_one_and_a_correction_makes_version_two(client):
    c, _ = client
    up = c.post("/ingest/document?filename=n.txt", headers=H, content=NOTE).json()
    sha = up["extraction"]["sha256"]
    assert up["extraction"]["version"] == 1
    r = c.post(f"/ingest/extractions/{sha}/corrections", headers=H,
               json={"changes": [{"field": "text", "before": "Totl charges", "after": "Total charges"}],
                     "reason": "OCR misread"}).json()
    assert r["version"] == 2 and "Total charges" in r["current"]["text"]
    fix = r["current"]["corrections"][0]
    assert fix["by"] == "coder@a.example" and fix["changes"][0]["before"] == "Totl charges"
    v1 = c.get(f"/ingest/extractions/{sha}?version=1").json()
    assert "Totl charges" in v1["body"]["text"]                         # the original reading is kept
    assert [x["kind"] for x in r["events"]] == ["extracted", "corrected"]
    assert c.get("/ingest/corrections").json()[0]["after"] == "Total charges"
    again = c.post("/ingest/document?filename=n.txt", headers=H, content=NOTE).json()
    assert again["extraction"]["version"] == 2                         # same bytes: versions kept, not reset


def test_correction_rules(client):
    c, _ = client
    sha = c.post("/ingest/document?filename=n.txt", headers=H, content=NOTE).json()["extraction"]["sha256"]
    bad = [({"field": "text", "before": "not there", "after": "x"}, 409),
           ({"field": "../etc", "before": 1, "after": 2}, 409)]
    for ch, code in bad:
        assert c.post(f"/ingest/extractions/{sha}/corrections", json={"changes": [ch], "reason": "r"}).status_code == code
    assert c.post(f"/ingest/extractions/{sha}/corrections", json={"changes": [], "reason": "r"}).status_code == 422
    assert c.post("/ingest/extractions/nope/corrections",
                  json={"changes": [{"field": "text", "before": "a", "after": "b"}], "reason": "r"}).status_code == 404


def test_record_field_correction_checks_the_value_before(tmp_path):
    s = ExtractionStore(tmp_path / "e.sqlite", "t")
    out = {"file": {"sha256": "a" * 64}, "text": "x", "class": {}, "record": {"total": 100, "lines": [{"amount": 5}]},
           "layout": {"engine": "basic"}, "route": "auto", "reasons": []}
    s.record(out, "f", "a@x")
    s.correct("a" * 64, "b@x", [{"field": "record.lines[0].amount", "before": 5, "after": 50}], "misread")
    with pytest.raises(ExtractionError):                     # someone else already changed it
        s.correct("a" * 64, "c@x", [{"field": "record.lines[0].amount", "before": 5, "after": 6}], "stale")
    with pytest.raises(ExtractionError):
        s.correct("a" * 64, "c@x", [{"field": "record.nope", "before": None, "after": 1}], "x")
    assert s.summary("a" * 64)["current"]["record"]["lines"][0]["amount"] == 50
    other = ExtractionStore(tmp_path / "e.sqlite", "other-tenant")
    with pytest.raises(LookupError):
        other.summary("a" * 64)


def test_erase_keeps_a_tombstone_and_removes_the_original(client):
    c, root = client
    sha = c.post("/ingest/document?filename=n.txt", headers=H, content=NOTE).json()["extraction"]["sha256"]
    assert (root / "originals" / sha[:2] / sha).exists()
    assert c.post(f"/ingest/extractions/{sha}/erase", json={"reason": "patient request"}).status_code == 400
    r = c.post(f"/ingest/extractions/{sha}/erase", json={"reason": "patient request", "confirm": True}).json()
    assert r["erased"] and "text" not in (r["current"] or {})
    assert not (root / "originals" / sha[:2] / sha).exists()
    assert r["events"][-1]["kind"] == "erased" and r["events"][-1]["reason"] == "patient request"
    assert c.post(f"/ingest/extractions/{sha}/corrections",
                  json={"changes": [{"field": "text", "before": "a", "after": "b"}], "reason": "r"}).status_code == 409


def test_an_erased_document_is_not_stored_or_read_again(client, monkeypatch):
    c, root = client
    up = c.post("/ingest/document?filename=n.txt&assemble=true", headers=H, content=NOTE).json()
    sha = up["extraction"]["sha256"]
    original = root / "originals" / sha[:2] / sha
    case = up["assembly"]["segments"][0]["case_id"]
    assert c.post(f"/ingest/extractions/{sha}/erase", headers=H, json={"reason": "patient request", "confirm": True}).status_code == 200
    assert not original.exists()
    for path in ("/ingest/document?filename=n.txt&assemble=true", "/ingest/document?filename=again.txt", "/ingest/document"):
        r = c.post(path, headers=H, content=NOTE)                        # the Cases page, the Run page, no name at all
        assert r.status_code == 409 and "was erased from this workspace on" in r.json()["detail"], path
        assert "Synthetic Person" not in r.text and "diabetes" not in r.text         # nothing of it comes back either
    assert not original.exists() and not any(p.is_file() for p in (root / "originals").rglob("*"))    # no copy is back on disk
    after = c.get(f"/ingest/extractions/{sha}").json()
    assert after["erased"] and [e["kind"] for e in after["events"]] == ["extracted", "erased"]       # nothing was added
    assert len(c.get(f"/ingest/cases/{case}").json()["documents"]) == 1
    # A document that only resembles it is another document, and is taken in as before.
    other = c.post("/ingest/document?filename=n2.txt", headers=H, content=NOTE + b" ")
    assert other.status_code == 200 and other.json()["extraction"]["sha256"] != sha
    # Erased by the retention sweep rather than at a person's request: the same rule.
    sha2 = other.json()["extraction"]["sha256"]
    monkeypatch.setenv("CODINGICT_EXTRACTION_RETENTION_DAYS", "0")
    assert c.post("/ingest/extractions/sweep", headers=H).json()["erased"] == [sha2]
    assert c.post("/ingest/document?filename=n2.txt", headers=H, content=NOTE + b" ").status_code == 409
    assert not any(p.is_file() for p in (root / "originals").rglob("*"))


def test_erasure_in_one_workspace_does_not_refuse_the_document_in_another(tmp_path):
    out = {"file": {"sha256": "c" * 64}, "text": "x", "class": {}, "record": {}, "layout": {"engine": "basic"},
           "route": "auto", "reasons": []}
    mine, theirs = ExtractionStore(tmp_path / "e.sqlite", "t"), ExtractionStore(tmp_path / "e.sqlite", "other-tenant")
    assert mine.erased("c" * 64) is None                          # never seen
    mine.record(out, "f", "a@x")
    theirs.record(out, "f", "b@x")
    assert mine.erased("c" * 64) is None                          # held
    mine.erase("c" * 64, "a@x", "patient request")
    assert mine.erased("c" * 64) and theirs.erased("c" * 64) is None and theirs.summary("c" * 64)["current"]["text"] == "x"


def test_retention_sweep(tmp_path):
    s = ExtractionStore(tmp_path / "e.sqlite", "t")
    out = {"file": {"sha256": "b" * 64}, "text": "x", "class": {}, "record": {}, "layout": {"engine": "basic"},
           "route": "auto", "reasons": []}
    s.record(out, "f", "a@x")
    assert s.sweep("ops")["erased"] == []                         # no retention period: keep everything
    import time
    assert s.sweep("ops", days=30, now=time.time() + 31 * 86400)["erased"] == ["b" * 64]
    assert s.summary("b" * 64)["erased"]
