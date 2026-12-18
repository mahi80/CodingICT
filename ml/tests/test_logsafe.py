"""Package 7 T3: note text never reaches application logs."""

from __future__ import annotations

import logging

import pytest

from codingict import logsafe
from test_pipeline import pipe  # noqa: F401


NOTE = (
    "CHIEF COMPLAINT: follow-up\n"
    "HPI: Secret Marker patient Jane Example has hypertension and takes lisinopril.\n"
    "ASSESSMENT AND PLAN:\n"
    "1. Essential hypertension - stable. Continue lisinopril 10 mg daily."
)
SECRET_LINE = "Secret Marker patient Jane Example has hypertension and takes lisinopril."


def test_T3_protected_note_text_is_redacted_from_messages_args_and_extra(caplog):
    log = logging.getLogger("codingict.test.notes")
    caplog.set_level(logging.INFO, logger="codingict.test.notes")
    with logsafe.protect(NOTE):
        log.info("coding %s", NOTE)
        log.info("processing note chars=%d", len(NOTE), extra={"note_text": NOTE, "chars": len(NOTE)})
        log.info("line: %s", SECRET_LINE)

    messages = [r.getMessage() for r in caplog.records]
    for message in messages:
        assert "Secret Marker" not in message and "Jane Example" not in message
        assert "lisinopril" not in message
    assert logsafe.REDACTED in messages[0] and logsafe.REDACTED in messages[2]
    assert "processing note chars=" in messages[1]
    assert caplog.records[1].chars == len(NOTE)
    assert logsafe.REDACTED in caplog.records[1].note_text
    combined = "\n".join(messages) + caplog.text
    assert NOTE not in combined and SECRET_LINE not in combined


def test_T3_protection_ends_when_context_exits(caplog):
    log = logging.getLogger("codingict.test.after")
    caplog.set_level(logging.INFO, logger="codingict.test.after")
    with logsafe.protect(NOTE):
        log.info("inside %s", SECRET_LINE)
    log.info("outside %s", SECRET_LINE)
    assert logsafe.REDACTED in caplog.records[0].getMessage()
    assert "Secret Marker" in caplog.records[1].getMessage()


def test_T3_workspace_submit_logs_metadata_without_note_text(pipe, tmp_path, caplog):  # noqa: F811
    from test_pipeline import _workspace
    p, _ = pipe
    ws = _workspace(p, tmp_path)
    caplog.set_level(logging.INFO, logger="codingict.notes")
    note = NOTE + "\nUnique secret suffix alpha-nine-seven."
    out = ws.submit(note, flow_id="pilot-shadow")
    assert out["encounter_id"]
    records = [r for r in caplog.records if r.name == "codingict.notes"]
    assert records, "note processing should be logged with safe metadata"
    text = "\n".join(r.getMessage() for r in records)
    assert "encounter " in text and "chars=" in text and "latency_ms=" in text
    assert "Secret Marker" not in text and "alpha-nine-seven" not in text
    assert note not in caplog.text and SECRET_LINE not in caplog.text
    audit = ws.audit(out["encounter_id"])
    assert audit and all("text" not in (e.get("payload") or {}) for e in audit)


def test_access_log_args_keep_their_shape():
    """uvicorn's access formatter unpacks record.args into five values; emptying them broke every access line."""
    import logging

    from codingict import logsafe
    from uvicorn.logging import AccessFormatter

    rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                            ("10.0.0.1:1", "GET", "/health", "1.1", 200), None)
    logsafe.redact_record(rec)
    assert "GET /health" in AccessFormatter("%(message)s", use_colors=False).format(rec)
    with logsafe.protect("Patient has severe chest pain radiating to the left arm"):
        rec = logging.LogRecord("uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
                                ("10.0.0.1:1", "POST", "/code", "1.1", 200), None)
        logsafe.redact_record(rec)
        assert len(rec.args) == 5
        assert "POST /code" in AccessFormatter("%(message)s", use_colors=False).format(rec)
