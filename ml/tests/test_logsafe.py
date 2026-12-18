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


# --------------------------------------------------------------------------- the request log keeps to the path
REQUEST = '%s - "%s %s HTTP/%s" %d'       # uvicorn's own request-log line


def test_the_request_log_drops_what_follows_the_question_mark(caplog):
    from uvicorn.logging import AccessFormatter
    caplog.set_level(logging.INFO, logger="uvicorn.access")
    log = logging.getLogger("uvicorn.access")
    log.info(REQUEST, "10.0.0.7:5123", "POST", "/ingest/document?filename=Asha%20Verma%20DH-204511.pdf&assemble=true", "1.1", 200)
    log.info(REQUEST, "10.0.0.7:5123", "GET", "/tpa/claims?patient=Asha+Verma", "1.1", 200)
    log.info(REQUEST, "10.0.0.7:5123", "GET", "/encounters/enc-1234567890", "1.1", 200)
    first, second, third = caplog.records[-3:]
    assert first.getMessage() == '10.0.0.7:5123 - "POST /ingest/document?... HTTP/1.1" 200'
    assert second.getMessage() == '10.0.0.7:5123 - "GET /tpa/claims?... HTTP/1.1" 200'
    assert third.getMessage() == '10.0.0.7:5123 - "GET /encounters/enc-1234567890 HTTP/1.1" 200'       # no query: as it was
    for record in (first, second):
        assert "Asha" not in str(record.__dict__) and "DH-204511" not in str(record.__dict__) and "filename=" not in str(record.__dict__)
    shown = AccessFormatter(fmt='%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False).format(first)
    assert shown == '10.0.0.7:5123 - "POST /ingest/document?... HTTP/1.1" 200 OK'                     # uvicorn's own formatter still reads it

    other = logging.getLogger("codingict.test.other")       # only the request log is cut: other lines are left alone
    caplog.set_level(logging.INFO, logger="codingict.test.other")
    other.info("%s %s %s", "a", "b", "what? why?")
    assert caplog.records[-1].getMessage() == "a b what? why?"


def test_a_running_server_writes_no_file_name_or_search_word_to_its_request_log(tmp_path, monkeypatch):
    """The whole way: a real server, a real request, and the line it writes."""
    import threading
    import time
    import urllib.request

    import uvicorn

    from codingict import api

    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.delenv("MULTI_TENANT", raising=False)
    (tmp_path / "models").mkdir()
    api.ws.cache_clear()
    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=0, log_level="info"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    lines: list[str] = []

    class Keep(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            lines.append(record.getMessage())
    keep = Keep()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started
        logging.getLogger("uvicorn.access").addHandler(keep)
        port = server.servers[0].sockets[0].getsockname()[1]
        note = b"SYNTHETIC DEMO DATA\nPatient Name: Asha Verma\nUHID: DH-204511\nProgress note: stable."
        for path, headers in ((f"/intake/document?filename=Asha%20Verma%20DH-204511.txt", {}),
                              ("/intake/document", {"X-File-Name": "Asha%20Verma%20DH-204511.txt"})):
            req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=note, method="POST", headers=headers)
            with urllib.request.urlopen(req, timeout=30) as r:
                assert r.status == 200
        for _ in range(100):
            if len(lines) >= 2:
                break
            time.sleep(0.05)
        assert lines == ['127.0.0.1:%s - "POST /intake/document?... HTTP/1.1" 200' % lines[0].split(":")[1].split(" ")[0],
                         '127.0.0.1:%s - "POST /intake/document HTTP/1.1" 200' % lines[1].split(":")[1].split(" ")[0]]
        assert "Asha" not in "".join(lines) and "DH-204511" not in "".join(lines)
    finally:
        logging.getLogger("uvicorn.access").removeHandler(keep)
        server.should_exit = True
        thread.join(timeout=15)
        api.ws.cache_clear()
