"""The two stand-alone scripts under scripts/integration: the sender a hospital's interface engine can copy, and the
stand-in billing system. They import nothing from the product, so these tests check that they agree with it."""
from __future__ import annotations

import importlib.util
import json
import threading
import urllib.request
from pathlib import Path

import pytest

from codingict import intake
from codingict.inbound_api import file_name
from codingict.outbox import Outbox, run_once
from codingict.outbox.sign import HEADER, sign

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts" / "integration"
CLAIM = {"encounter_id": "enc-1", "icd10": [{"code": "E03.9", "title": "Hypothyroidism, unspecified"}],
         "em": {"code": "99212", "title": ""}, "source": "coder"}


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_sender_never_sends_a_key_without_https():
    send = _load("send_document")
    assert send.address("https://codingict.example/") == "https://codingict.example/inbound/documents"
    assert send.address("http://localhost:3100") == "http://localhost:3100/inbound/documents"
    for bad in ("http://codingict.example", "ftp://codingict.example", "codingict.example", ""):
        with pytest.raises(ValueError):
            send.address(bad)
    assert send.main(["send_document.py"]) == 1                       # no arguments: says how, sends nothing


def test_the_file_sender_keeps_the_key_to_https_and_sends_only_the_name_of_the_file(tmp_path, monkeypatch):
    send = _load("send_file")
    assert send.address("https://codingict.example/") == "https://codingict.example/inbound/files"
    assert send.address("http://127.0.0.1:3100") == "http://127.0.0.1:3100/inbound/files"
    for bad in ("http://codingict.example", "ftp://codingict.example", "codingict.example", ""):
        with pytest.raises(ValueError):
            send.address(bad)
    r = send.request("https://codingict.example", b"%PDF-1.4", "cik_x", "C:\\scans\\ward 3\\\u0930\u093f\u092a\u094b\u0930\u094d\u091f.pdf")
    assert r.get_method() == "POST" and r.full_url == "https://codingict.example/inbound/files" and r.data == b"%PDF-1.4"
    assert r.get_header("Authorization") == "Bearer cik_x" and r.get_header("Content-type") == "application/octet-stream"
    name = r.get_header("X-file-name")
    assert name.isascii() and "ward" not in name and "scans" not in name          # the folders stay on the sender's side,
    assert file_name(name) == "\u0930\u093f\u092a\u094b\u0930\u094d\u091f.pdf"
    assert send.request("https://codingict.example", b"x", "cik_x").get_header("X-file-name") is None
    assert send.main(["send_file.py"]) == 1                                       # no arguments: says how, sends nothing
    big = tmp_path / "big.bin"
    big.write_bytes(b"0" * (send.MAX_BYTES + 1))
    monkeypatch.setenv("CODINGICT_KEY", "cik_x")
    assert send.main(["send_file.py", "http://localhost:9", str(big)]) == 1       # too large: refused here, nothing is sent
    assert send.MAX_BYTES == intake.MAX_BYTES and send.DOOR == "/inbound/files"


@pytest.mark.parametrize("name, code", [("send_document", 301), ("send_document", 302), ("send_document", 303),
                                        ("send_file", 302), ("send_file", 307), ("read_results", 302)])
def test_a_sender_does_not_follow_a_redirect_with_the_key(name, code, tmp_path, monkeypatch, capsys):
    """urllib repeats a redirected POST as a GET at the new address, with the Authorization header and without the
    body, and hands back that address's answer: the key would go to another host and the sender would report a
    document as received that went nowhere."""
    import http.server
    seen: list[tuple[str, str | None]] = []

    class Elsewhere(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _answer(self):
            seen.append((self.command, self.headers.get("Authorization")))
            self.send_response(200); self.send_header("content-length", "2"); self.end_headers(); self.wfile.write(b"{}")
        do_GET = do_POST = _answer

    class Redirects(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            self.send_response(code); self.send_header("Location", f"http://127.0.0.1:{other.server_address[1]}/taken")
            self.send_header("content-length", "0"); self.end_headers()
        do_GET = do_POST

    other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)
    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirects)
    for s in (other, site):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        send = _load(name)
        base = f"http://127.0.0.1:{site.server_address[1]}"
        if name == "read_results":
            status, reply = send.read(base, "cik_secret")
            assert status == code and seen == [] and "redirects to" in reply["detail"]
            return
        status, reply = send.send(base, b"MSH|^~\\&|synthetic", "cik_secret")
        assert status == code and seen == []                                       # reported, not followed
        assert f"redirects to 127.0.0.1:{other.server_address[1]}" in reply["detail"] and "nothing was sent there" in reply["detail"]
        doc = tmp_path / "note.hl7"
        doc.write_bytes(b"MSH|^~\\&|synthetic")
        monkeypatch.setenv("CODINGICT_KEY", "cik_secret")
        assert send.main([f"{name}.py", base, str(doc)]) == 1 and seen == []       # and it does not say "received"
        assert str(code) in capsys.readouterr().out
    finally:
        other.shutdown(); site.shutdown(); other.server_close(); site.server_close()


def test_the_receiver_checks_what_the_server_signs():
    rx = _load("receive_claims").Receiver("shared-secret")
    body = json.dumps(CLAIM, sort_keys=True).encode()
    good = sign("shared-secret", body, 1000)                          # the product's own signature
    assert rx.take(body, good, "key-1", now=1001) == (200, {"accepted": True, "duplicate": False})
    assert rx.take(body, good, "key-1", now=1002)[1]["reason"] == "replayed request"          # the same request again
    assert rx.take(body, sign("shared-secret", body, 1003), "key-1", now=1003) == (200, {"accepted": True, "duplicate": True})
    assert rx.listing()["count"] == 1 and rx.listing()["claims"][0]["codes"] == ["E03.9"] and rx.listing()["claims"][0]["em"] == "99212"
    for signature, at, why in ((sign("another-secret", body, 1000), 1001, "signature does not match"),
                               (sign("shared-secret", body + b" ", 1000), 1001, "signature does not match"),
                               (sign("shared-secret", body, 1000), 1000 + 301, "timestamp outside the allowed window"),
                               ("nonsense", 1001, "malformed signature header"), (None, 1001, "malformed signature header")):
        status, out = rx.take(body, signature, "key-2", now=at)
        assert status == 401 and out["reason"] == why
    assert rx.take(body, sign("shared-secret", body, 2000), None, now=2000)[0] == 400         # no idempotency key
    assert rx.listing()["count"] == 1
    with pytest.raises(ValueError):
        _load("receive_claims").Receiver("")                           # no secret: it must not accept anything


def test_a_claim_sent_from_the_outbox_arrives_signed_over_http(tmp_path):
    receive = _load("receive_claims")
    server, _ = receive.serve(0, "shared-secret", quiet=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://localhost:{server.server_port}/claims"
        box = Outbox(tmp_path / "outbox.sqlite")
        box.enqueue(CLAIM, url, "human")
        assert run_once(box, "shared-secret") == {"acknowledged": 1, "retry": 0, "dead": 0}
        assert box.counts() == {"acknowledged": 1}
        got = json.loads(urllib.request.urlopen(url, timeout=10).read())
        assert got["count"] == 1 and got["claims"][0]["encounter_id"] == "enc-1" and got["claims"][0]["codes"] == ["E03.9"]
        box.enqueue({**CLAIM, "encounter_id": "enc-2"}, url, "human")
        assert run_once(box, "a-different-secret")["dead"] == 1        # a receiver refuses what it cannot verify; nothing is retried blindly
        assert json.loads(urllib.request.urlopen(url, timeout=10).read())["count"] == 1
        unsigned = urllib.request.Request(url, data=b"{}", method="POST", headers={"Idempotency-Key": "k"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(unsigned, timeout=10)
        assert e.value.code == 401 and HEADER
    finally:
        server.shutdown()
        server.server_close()


def test_the_reader_keeps_the_key_to_https_and_asks_only_for_a_message_id(monkeypatch, capsys):
    from codingict import integrations
    read = _load("read_results")
    assert read.address("https://codingict.example/") == "https://codingict.example/inbound/messages"
    assert read.address("http://localhost:3100", "in-0123456789abcdef") == "http://localhost:3100/inbound/messages/in-0123456789abcdef"
    for bad in ("http://codingict.example", "ftp://codingict.example", ""):
        with pytest.raises(ValueError):
            read.address(bad)
    for not_an_id in ("../encounters", "in-123", "enc-1?x=1", "in-0123456789abcdef/../../x"):
        with pytest.raises(ValueError):
            read.address("https://codingict.example", not_an_id)
    assert read.RESULTS == integrations.RESULTS and read.MESSAGE_ID.pattern == integrations.MESSAGE_ID.pattern
    assert read.main(["read_results.py"]) == 1
    monkeypatch.setenv("CODINGICT_KEY", "cik_x")
    assert read.main(["read_results.py", "https://codingict.example", "../encounters"]) == 1   # nothing is sent
    assert "message id" in capsys.readouterr().err
