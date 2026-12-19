"""Security and privacy pack: PHI-safe log scanning and retention/deletion."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone

import pytest

from codingict import logsafe, privacy


NOTE = (
    "HPI: Secret Marker patient Jane Example has hypertension and takes lisinopril.\n"
    "ASSESSMENT: Essential hypertension, stable."
)
SECRET_LINE = "Secret Marker patient Jane Example has hypertension and takes lisinopril."


def test_scan_flags_direct_identifiers_without_echoing_them():
    text = (
        "ok encounter e1 chars=42 latency_ms=3\n"
        "email a.patient@example.org ABHA 12-3456-7890-1234 Aadhaar 1234 5678 9012 "
        "PAN ABCDE1234F SSN 123-45-6789 phone +91 9876543210\n"
    )
    report = privacy.scan_text(text)
    assert report["clean"] is False
    kinds = {f["kind"] for f in report["findings"]}
    assert {"email", "abha", "aadhaar", "pan", "ssn", "phone"} <= kinds
    assert all(f["line"] == 2 for f in report["findings"])
    rendered = json.dumps(report)
    for raw in ("a.patient@example.org", "12-3456-7890-1234", "1234 5678 9012", "ABCDE1234F", "123-45-6789",
                "9876543210"):
        assert raw not in rendered


def test_scan_flags_protected_note_text_and_passes_safe_metadata():
    dirty = privacy.scan_text(f"coding encounter e1 note={SECRET_LINE}", protected=[NOTE])
    assert not dirty["clean"]
    assert dirty["findings"] == [{"kind": "protected", "line": 1, "column": 26}]
    assert "Secret Marker" not in json.dumps(dirty) and "lisinopril" not in json.dumps(dirty)

    clean = privacy.scan_text("encounter e1 chars=128 latency_ms=44 route=review", protected=[NOTE])
    assert clean["clean"] is True and clean["findings"] == []

    assert privacy.scan_text("")["clean"] is True


def test_logsafe_redaction_passes_the_scanner():
    report = privacy.logsafe_self_check(NOTE)
    assert report["clean"] is True and report["findings"] == []
    assert logsafe.REDACTED in report["redacted"] and "Secret Marker" not in report["redacted"]


def test_audit_logs_checks_files_and_directories_without_mutating_them(tmp_path):
    good = tmp_path / "good.log"
    bad = tmp_path / "bad.log"
    good.write_text("encounter e1 processed chars=10\n", encoding="utf-8")
    bad.write_text(f"line one\nleaked: {SECRET_LINE}\n", encoding="utf-8")
    report = privacy.audit_logs([tmp_path], protected=[NOTE])
    assert report["clean"] is False and report["files_checked"] == 2
    assert [(f["file"], f["line"], f["kind"]) for f in report["findings"]] == [
        (str(bad), 2, "protected")]
    with pytest.raises(FileNotFoundError):
        privacy.audit_logs([tmp_path / "missing.log"])


def _touch(path, when):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x", encoding="utf-8")
    os.utime(path, (when, when))


def test_retention_plan_and_confirm_gated_purge(tmp_path):
    now = datetime(2026, 12, 17, tzinfo=timezone.utc)
    now_ts = now.timestamp()
    old = now_ts - 100 * 86400
    _touch(tmp_path / "originals" / "aa" / ("a" * 64), now_ts - 400 * 86400)
    _touch(tmp_path / "originals" / "bb" / ("b" * 64), old)
    _touch(tmp_path / "jobs" / "old.log", old)
    _touch(tmp_path / "jobs" / "new.log", now_ts - 86400)
    _touch(tmp_path / "e2e" / "run-old.json", old)
    _touch(tmp_path / "datasets" / "old.csv", now_ts - 200 * 86400)
    _touch(tmp_path / "flows" / "keep.json", old)  # not a managed purge directory

    plan = privacy.plan_purge(tmp_path, now=now)
    expired = {item["path"] for item in plan["expired"]}
    assert expired == {
        f"originals/aa/{'a' * 64}", "jobs/old.log", "e2e/run-old.json", "datasets/old.csv"}
    assert plan["kept"] == 2 and plan["total_expired"] == 4

    dry = privacy.purge_expired(tmp_path, now=now)
    assert dry["dry_run"] is True and dry["deleted"] == [] and dry["freed_bytes"] == 0
    for relative in expired:
        assert (tmp_path / relative).exists()

    only_jobs = privacy.purge_expired(tmp_path, now=now, categories=["jobs"], confirm=True)
    assert [item["path"] for item in only_jobs["deleted"]] == ["jobs/old.log"]
    assert not (tmp_path / "jobs" / "old.log").exists() and (tmp_path / "jobs" / "new.log").exists()
    assert (tmp_path / "e2e" / "run-old.json").exists()

    everything = privacy.purge_expired(tmp_path, now=now, confirm=True)
    assert {item["path"] for item in everything["deleted"]} == expired - {"jobs/old.log"}
    for relative in expired:
        assert not (tmp_path / relative).exists()
    assert (tmp_path / "jobs" / "new.log").exists() and (tmp_path / "flows" / "keep.json").exists()
    assert everything["freed_bytes"] == 3  # the three remaining expired files, one byte each

    with pytest.raises(privacy.PrivacyError):
        privacy.plan_purge(tmp_path, categories=["models"])


def test_custom_retention_days_and_validation(tmp_path):
    now = time.time()
    _touch(tmp_path / "jobs" / "recent.log", now - 3 * 86400)
    assert privacy.plan_purge(tmp_path, now=now)["total_expired"] == 0
    plan = privacy.plan_purge(tmp_path, now=now, days={"jobs": 2})
    assert [item["path"] for item in plan["expired"]] == ["jobs/recent.log"]
    with pytest.raises(privacy.PrivacyError):
        privacy.retention_policy({"unknown": 1})
    with pytest.raises(privacy.PrivacyError):
        privacy.retention_policy({"jobs": -1})


def test_delete_original_is_scoped_to_the_hash_path(tmp_path):
    sha = "c" * 64
    target = tmp_path / "originals" / "cc" / sha
    _touch(target, 1_700_000_000)
    with pytest.raises(privacy.PrivacyError):
        privacy.delete_original(tmp_path, "../users.sqlite")
    with pytest.raises(privacy.PrivacyError):
        privacy.delete_original(tmp_path, sha.upper())
    assert privacy.delete_original(tmp_path, sha) is True
    assert not target.exists() and not target.parent.exists()
    assert privacy.delete_original(tmp_path, sha) is False


def test_security_report_has_threat_model_flows_and_retention():
    report = privacy.build_security_report()
    assert json.loads(json.dumps(report)) == report
    assert len(report["threat_model"]) >= 8
    for threat in report["threat_model"]:
        assert {"id", "threat", "surface", "mitigation", "status", "evidence"} <= set(threat)
    flows = report["data_flows"]
    assert {f["id"] for f in flows} >= {"F01", "F03", "F06", "F07", "F09", "F11", "F12", "F13"}
    assert all({"id", "source", "destination", "data", "phi", "transport", "storage", "controls"} <= set(f)
               for f in flows)
    assert any(f["id"] == "F07" and "off by default" in f["controls"] for f in flows)
    assert {item["category"] for item in report["retention"]["auto_purge"]} == set(privacy.DEFAULT_RETENTION_DAYS)
    assert any("tpa.sqlite" in item["store"] for item in report["retention"]["retained_state"])
    assert report["logging"]["scan_patterns"]


def test_cli_report_and_scan_logs(tmp_path, capsys):
    assert privacy.main(["report"]) == 0
    assert json.loads(capsys.readouterr().out)["version"] == 1
    log = tmp_path / "leak.log"
    log.write_text("line\nemail someone@example.org\n", encoding="utf-8")
    assert privacy.main(["scan-logs", str(log)]) == 1
    findings = json.loads(capsys.readouterr().out)["findings"]
    assert findings[0]["kind"] == "email" and findings[0]["line"] == 2
    good = tmp_path / "good.log"
    good.write_text("encounter e1 ok\n", encoding="utf-8")
    assert privacy.main(["scan-logs", str(good)]) == 0
    assert json.loads(capsys.readouterr().out)["clean"] is True
