"""scripts/integration/mllp_relay.py: HL7 v2 over MLLP inside a hospital network, relayed to the door over HTTPS.

The relay is a script a hospital copies and runs; it imports nothing from the product. These tests check that it
frames messages as MLLP does, answers each one with an acknowledgement the sender can act on, keeps nothing and logs
no message, lets only allowed machines send, never sends the key anywhere but the server's own address, and that the
whole way works against the real door: sender, relay, server, acknowledgement.
"""
from __future__ import annotations

import http.server
import importlib.util
import socket
import threading
import time
from pathlib import Path

import pytest

from codingict import api, inbound_api, integrations, interop, interop_api

ROOT = Path(__file__).resolve().parents[2]
HL7 = (Path(__file__).parent / "interop_samples" / "mdm_t02.hl7").read_bytes()
ADT = (Path(__file__).parent / "interop_samples" / "adt_a01.hl7").read_bytes()
VT, FS, CR = b"\x0b", b"\x1c", b"\x0d"


def _load():
    spec = importlib.util.spec_from_file_location("mllp_relay", ROOT / "scripts" / "integration" / "mllp_relay.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


relay = _load()


def _fields(message: bytes, segment: bytes) -> list[bytes]:
    return next(s for s in message.split(b"\r") if s.startswith(segment)).split(b"|")


# --------------------------------------------------------------------------- framing
def test_messages_are_taken_out_of_the_stream_whole_however_they_arrive():
    one, two = b"MSH|^~\\&|A\rPID|1\r", b"MSH|^~\\&|B\rPID|2\r"
    buffer = bytearray(VT + one + FS + CR + VT + two + FS + CR)
    assert relay.frames(buffer) == [one, two] and buffer == b""                    # two in one read
    buffer = bytearray()
    got = []
    for byte in VT + one + FS + CR + b"\r\n" + VT + two + FS:                      # one byte at a time, noise between
        buffer.append(byte)
        got += relay.frames(buffer)
    assert got == [one, two]
    buffer = bytearray(b"noise" + VT + one[:9])                                    # unfinished: kept for the next read
    assert relay.frames(buffer) == [] and buffer == VT + one[:9]
    buffer += one[9:] + FS + CR
    assert relay.frames(buffer) == [one]
    buffer = bytearray(VT + b"MSH|half a mess" + VT + two + FS + CR)               # the sender started over
    assert relay.frames(buffer) == [two]
    assert relay.frames(bytearray(b"\r\n\r\n")) == [] and relay.frame(one) == VT + one + FS + CR


def test_a_message_that_never_ends_is_not_held_for_ever():
    buffer = bytearray(VT + b"x" * relay.MAX_BYTES)
    assert relay.frames(buffer) == []                                              # still within the limit: wait for more
    buffer += b"xx"
    with pytest.raises(relay.TooLarge):
        relay.frames(buffer)


# --------------------------------------------------------------------------- the acknowledgement
def test_the_acknowledgement_answers_the_message_it_is_for():
    a = relay.ack(HL7, "AA", "coded", now=1_800_000_000)
    msh, msa = _fields(a, b"MSH"), _fields(a, b"MSA")
    sent = _fields(HL7, b"MSH")
    assert a.endswith(b"\r") and a.count(b"\r") == 2 and msh[1] == b"^~\\&"
    assert (msh[2], msh[3], msh[4], msh[5]) == (sent[4], sent[5], sent[2], sent[3])          # sender and receiver change places
    assert msh[8] == b"ACK^T02^ACK" and msh[10] == sent[10] and msh[11] == sent[11]           # same processing id and version
    assert msh[9] != sent[9] and 1 <= len(msh[9]) <= 20 and len(msh[6]) == 14                 # its own control id, a time stamp
    assert msa == [b"MSA", b"AA", sent[9], b"coded"]                                          # MSA-2: the message's control id
    assert relay.ack(HL7, "AE", "x")[:3] == b"MSH" and _fields(relay.ack(HL7, "AE", "x"), b"MSH")[9] != msh[9]


def test_the_words_in_an_acknowledgement_cannot_break_it():
    hostile = "refused: a|b^c~d\\e&f\rMSA|AA|forged\nline " + "é" + "x" * 200
    msa = _fields(relay.ack(HL7, "AR", hostile), b"MSA")
    assert len(msa) == 4 and msa[1] == b"AR" and len(msa[3]) <= 80 and msa[3].isascii()
    assert not set(msa[3]) & set(b"|^~\\&\r\n") and msa[3].startswith(b"refused: a b c d e f")
    assert relay.ack(HL7, "AR", hostile).count(b"\r") == 2                                    # still two segments


def test_a_message_with_its_own_separators_or_no_header_still_gets_an_answer():
    odd = b"MSH#*~\\&#LAB#SITE#CODINGICT#CODER#20270115##ORU*R01#77#T#2.3\rPID#1\r"
    a = relay.ack(odd, "AA", "received")
    msh, msa = a.split(b"\r")[0].split(b"#"), a.split(b"\r")[1].split(b"#")
    assert msh[1] == b"*~\\&" and msh[2:6] == [b"CODINGICT", b"CODER", b"LAB", b"SITE"] and msh[8] == b"ACK*R01*ACK"
    assert msa == [b"MSA", b"AA", b"77", b"received"] and msh[10:12] == [b"T", b"2.3"]
    assert relay.header(b"hello, not HL7") is None and relay.header(b"MSH") is None
    plain = relay.ack(b"hello, not HL7", "AR", "refused: not an HL7 v2 message")
    assert _fields(plain, b"MSH")[8] == b"ACK" and _fields(plain, b"MSA")[:3] == [b"MSA", b"AR", b""]
    assert relay.header(b"\r\n" + HL7.replace(b"\r", b"\n"))["control_id"] == b"MSG0001"      # line feeds, leading blank line
    assert relay.header(b"\xef\xbb\xbf" + HL7)["control_id"] == b"MSG0001"                    # a file saved with a byte order mark
    for not_a_separator in (b"MSH\rPID|1||SYN\r", b"MSHA^~\\&A", b"MSH ^~\\& x y", b"MSH\x00^~\\&\x00"):
        assert relay.header(not_a_separator) is None, not_a_separator
        assert _fields(relay.ack(not_a_separator, "AR", "refused"), b"MSA")[:2] == [b"MSA", b"AR"]


def test_each_answer_of_the_server_tells_the_sender_what_to_do():
    d = relay.decide
    assert d(200, {"status": "coded"}) == ("AA", "coded", "coded")
    assert d(200, {"status": "coded", "duplicate": True}) == ("AA", "coded (received before)", "coded (received before)")
    assert d(200, {}) == ("AA", "received", "received")
    # Received, and the server will not code it: the sender must not send it again, and must not read "coded" either.
    why = "inpatient coding is not supported; a coder must handle this document"
    assert d(200, {"status": "route_to_person", "reason": why}) == ("AA", "not coded: " + why, "received, not coded")
    assert len("not coded: " + why) <= 80                                          # MSA-3 holds 80 characters
    assert d(200, {"status": "route_to_person", "duplicate": True}) == (
        "AA", "not coded: a person must handle this document", "received, not coded (received before)")
    # Refused for what it is. The server's reason goes to the sender, never to the log: it may quote the message.
    assert d(422, {"status": "rejected", "reason": "ADT^A01 carries no note"}) == ("AR", "refused: ADT^A01 carries no note", "refused")
    assert d(413, {"detail": "document is larger than 2 MB"}) == ("AR", "refused: document is larger than 2 MB", "refused")
    assert d(422, {}) == ("AR", "refused: not a document the server reads", "refused")
    for status in (0, 400, 401, 403, 404, 409, 429, 500, 502, 503, 301, 302, 308):  # nothing wrong with the message: keep it
        code, text, said = d(status, {"reason": "PID|1||SYN123", "detail": "PID|1||SYN123"})
        assert code == "AE" and text == said and text.startswith("not delivered, send it again later: "), status
        assert "SYN123" not in text                                                # only the relay's own words
    assert "key was refused" in d(401, {})[1] and "could not be reached" in d(0, {})[1]
    assert "still working on this message" in d(409, {})[1] and "too many messages" in d(429, {})[1]
    assert "redirects elsewhere (302)" in d(302, {})[1] and d(500, {})[1].endswith("the server answered 500")


# --------------------------------------------------------------------------- where the key may go
def test_the_key_goes_only_to_the_servers_own_address():
    assert relay.address("https://codingict.example/") == "https://codingict.example/inbound/documents"
    assert relay.address("http://127.0.0.1:3100") == "http://127.0.0.1:3100/inbound/documents"
    for bad in ("http://codingict.example", "ftp://codingict.example", "codingict.example", ""):
        with pytest.raises(ValueError):
            relay.address(bad)


def test_a_redirect_is_not_followed_with_the_key():
    """urllib follows a redirect of a POST and takes the Authorization header along, to whatever host is named."""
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
            self.send_response(302); self.send_header("Location", f"http://127.0.0.1:{other.server_address[1]}/taken")
            self.send_header("content-length", "0"); self.end_headers()

    other = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)
    site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirects)
    for s in (other, site):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        status, _ = relay.forward(f"http://127.0.0.1:{site.server_address[1]}/inbound/documents", "cik_secret", HL7, timeout=10)
        assert status == 302 and seen == []                                       # reported, not followed
        assert relay.decide(status, {})[0] == "AE" and "redirects elsewhere (302)" in relay.decide(status, {})[1]
        wrong = relay.check_key(f"http://127.0.0.1:{site.server_address[1]}/inbound/documents", "cik_secret", timeout=10)
        assert "redirects elsewhere (302)" in wrong and seen == []                 # the start-up test of the key too
    finally:
        other.shutdown(); site.shutdown(); other.server_close(); site.server_close()


# --------------------------------------------------------------------------- the whole way, against the real door
INPATIENT = HL7.replace(b"MSG0001", b"MSG0009").replace(b"PV1|1|O|", b"PV1|1|I|")


def _coded(doc, flow_id, actor):
    """Stands in for the coding flow, as in test_inbound_door.py: these tests are about the way in. Like the real
    one (interop_api.code_document) it does not code an inpatient note."""
    if doc.setting == "inpatient":
        return {"status": "route_to_person", "reason": "inpatient coding is not supported; a coder must handle this document"}
    _coded.calls.append(actor)
    return {"status": "coded", "payer": None, "payer_record": None, "notes": [],
            "encounter": {"encounter_id": f"enc-{len(_coded.calls):04d}", "status": "pending_review",
                          "result": {"codes": [{"code": "I10"}], "em": {"code": "99213"}}}}


class _Web(http.server.BaseHTTPRequestHandler):
    """Stands in for the web service's /inbound/documents route (web/app/inbound/documents/route.ts): it takes the
    bearer key and the body, and passes them to the API as x-integration-key. Nothing else goes through."""
    api_port = 0

    def log_message(self, *a):
        pass

    def do_POST(self):
        import urllib.error
        import urllib.request
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        key = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        req = urllib.request.Request(f"http://127.0.0.1:{self.api_port}{self.path}", data=body, method="POST",
                                     headers={"x-integration-key": key})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def way(tmp_path, monkeypatch):
    """The whole way on this machine: a real API server with one key, a stand-in for the web service in front of it,
    and the relay in front of that. Yields (the relay's address, its log lines, the relay, a client for the API)."""
    import uvicorn
    from fastapi.testclient import TestClient

    for name in ("MULTI_TENANT", "BACKEND_TOKEN", "INBOUND_PER_MINUTE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    monkeypatch.setattr(interop_api, "code_document", _coded)
    _coded.calls = []
    (tmp_path / "models").mkdir()
    api.ws.cache_clear(); integrations.store_for.cache_clear(); inbound_api._HITS.clear()
    server = uvicorn.Server(uvicorn.Config(api.app, host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    assert server.started
    monkeypatch.setattr(_Web, "api_port", server.servers[0].sockets[0].getsockname()[1])
    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Web)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    client = TestClient(api.app)
    key = client.post("/connections/keys", json={"name": "Ward HIS (MLLP)"}).json()["key"]
    lines: list[str] = []
    r = relay.Relay(("127.0.0.1", 0), relay.address(f"http://127.0.0.1:{web.server_address[1]}"), key, log=lines.append, timeout=30)
    threading.Thread(target=r.serve_forever, daemon=True).start()
    try:
        yield ("127.0.0.1", r.server_address[1]), lines, r, client
    finally:
        r.shutdown(); r.server_close()
        web.shutdown(); web.server_close()
        server.should_exit = True
        thread.join(timeout=15)
        api.ws.cache_clear(); integrations.store_for.cache_clear(); inbound_api._HITS.clear()


def test_a_message_sent_over_mllp_is_coded_and_acknowledged(way):
    to, lines, _, client = way
    a = relay.send(to, HL7, timeout=60)
    assert _fields(a, b"MSA") == [b"MSA", b"AA", b"MSG0001", b"coded"] and _fields(a, b"MSH")[8] == b"ACK^T02^ACK"
    assert _coded.calls == ["system:Ward HIS (MLLP)"]
    (row,) = client.get("/connections/received").json()["messages"]
    assert row["status"] == "coded" and row["format"] == "hl7v2" and row["source_ref"] == "MSG0001" and row["bytes"] == len(HL7)

    again = relay.send(to, HL7, timeout=60)                                        # the sender did not see the answer and resends
    assert _fields(again, b"MSA")[1:] == [b"AA", b"MSG0001", b"coded (received before)"] and len(_coded.calls) == 1
    assert len(client.get("/connections/received").json()["messages"]) == 1

    refused = relay.send(to, ADT, timeout=60)                                      # a message that carries no note
    msa = _fields(refused, b"MSA")
    assert msa[1] == b"AR" and msa[2] == _fields(ADT, b"MSH")[9] and msa[3].startswith(b"refused: ADT A01 carries no note")
    junk = relay.send(to, b"hello, this is not HL7", timeout=60)                   # never sent on: the relay answers itself
    assert _fields(junk, b"MSA") == [b"MSA", b"AR", b"", b"refused: not an HL7 v2 message (no MSH segment)"]
    assert len(client.get("/connections/received").json()["messages"]) == 2

    # The log: one line a message, with its control id, size and answer, and nothing of what it said.
    assert len(lines) == 4 and all("Synthetic" not in x and "SYN123" not in x and "PID" not in x for x in lines)
    assert f"MSG0001 {len(HL7)}B -> 200 AA coded" in lines[0] and lines[1].endswith("-> 200 AA coded (received before)")
    assert lines[2].endswith("-> 422 AR refused") and lines[3].endswith("-> - AR refused")


def test_a_note_the_server_will_not_code_is_acknowledged_as_received_and_says_so(way):
    """Inpatient and emergency notes are not coded. The server has the message and sending it again changes nothing,
    so the answer is AA; MSA-3 and the log must not let anyone read that as coded."""
    to, lines, _, client = way
    a = relay.send(to, INPATIENT, timeout=60)
    assert _fields(a, b"MSA") == [b"MSA", b"AA", b"MSG0009",
                                  b"not coded: inpatient coding is not supported; a coder must handle this document"]
    assert _coded.calls == [] and lines[-1].endswith(f"MSG0009 {len(INPATIENT)}B -> 200 AA received, not coded")
    (row,) = client.get("/connections/received").json()["messages"]
    assert row["status"] == "route_to_person" and row["source_ref"] == "MSG0009"
    again = relay.send(to, INPATIENT, timeout=60)
    assert _fields(again, b"MSA")[1] == b"AA" and lines[-1].endswith("-> 200 AA received, not coded (received before)")
    assert len(client.get("/connections/received").json()["messages"]) == 1 and _coded.calls == []


def test_a_message_over_the_limit_is_refused_by_the_relay_and_never_sent_on(monkeypatch):
    """A message a little over 2 MB can arrive whole (its end comes in the same read that takes it over the limit)."""
    def never(*a, **k):
        raise AssertionError("sent on")
    monkeypatch.setattr(relay, "forward", never)
    lines: list[str] = []
    r = relay.Relay(("127.0.0.1", 0), "http://127.0.0.1:9/inbound/documents", "cik_x", log=lines.append)
    try:
        big = HL7 + b"OBX|9|TX|||" + b"x" * (relay.MAX_BYTES - len(HL7)) + b"\r"
        assert relay.MAX_BYTES < len(big) < relay.MAX_BYTES + 65536
        a = relay.Connection.answer(r, "10.1.2.40", big)
        assert _fields(a, b"MSA") == [b"MSA", b"AR", b"MSG0001", b"refused: larger than 2 MB"]
        assert lines == [lines[0]] and lines[0].endswith(f"10.1.2.40 MSG0001 {len(big)}B -> - AR refused")
        buffer = bytearray(relay.frame(big))
        assert relay.frames(buffer) == [big]                                       # the framing lets it through to be answered
    finally:
        r.server_close()


def test_several_messages_on_one_connection_are_answered_in_turn(way):
    to, _, _, client = way
    second = HL7.replace(b"MSG0001", b"MSG0002")
    with socket.create_connection(to, timeout=60) as s:
        s.sendall(relay.frame(HL7) + relay.frame(second))                          # both at once, as a queue is flushed
        buffer, got = bytearray(), []
        while len(got) < 2:
            buffer += s.recv(65536)
            got += relay.frames(buffer)
    assert [_fields(a, b"MSA")[1:3] for a in got] == [[b"AA", b"MSG0001"], [b"AA", b"MSG0002"]]
    assert sorted(m["source_ref"] for m in client.get("/connections/received").json()["messages"]) == ["MSG0001", "MSG0002"]


def test_when_the_server_cannot_take_it_the_sender_is_told_to_keep_the_message(way, monkeypatch):
    to, lines, r, client = way
    good = r.key
    r.key = good[:-4] + ("0000" if not good.endswith("0000") else "1111")          # a key the server never made
    a = relay.send(to, HL7, timeout=60)
    assert _fields(a, b"MSA")[1:3] == [b"AE", b"MSG0001"] and b"key was refused" in _fields(a, b"MSA")[3]
    assert client.get("/connections/received").json()["messages"] == [] and _coded.calls == []
    r.key, r.door = good, "http://127.0.0.1:9/inbound/documents"                   # nothing listens there
    a = relay.send(to, HL7, timeout=60)
    assert _fields(a, b"MSA")[1] == b"AE" and b"could not be reached" in _fields(a, b"MSA")[3]
    assert [x.split(" -> ")[1] for x in lines] == ["401 AE not delivered, send it again later: the key was refused",
                                                  "no answer AE not delivered, send it again later: the server could not be reached"]

    def boom(*a, **k):
        raise RuntimeError("PID|1||SYN123 a detail that must not reach the log")
    monkeypatch.setattr(relay, "forward", boom)                                    # the relay itself trips
    a = relay.send(to, HL7, timeout=60)
    assert _fields(a, b"MSA")[1:3] == [b"AE", b"MSG0001"] and "SYN123" not in lines[-1] and "relay error (RuntimeError)" in lines[-1]


def test_the_key_is_tested_at_the_start_without_sending_a_message(way):
    _, _, r, client = way
    assert relay.check_key(r.door, r.key) is None                                  # accepted, and nothing was recorded
    assert client.get("/connections/received").json()["messages"] == []
    wrong = relay.check_key(r.door, r.key[:-4] + "ffff" if not r.key.endswith("ffff") else r.key[:-4] + "0000")
    assert wrong and "refused the key" in wrong
    assert "could not be reached" in relay.check_key("http://127.0.0.1:9/inbound/documents", r.key, timeout=5)


# --------------------------------------------------------------------------- who may send, and how much
def test_only_allowed_machines_may_send_and_a_network_address_needs_them_named(monkeypatch, capsys):
    lines: list[str] = []
    r = relay.Relay(("127.0.0.1", 0), "http://127.0.0.1:9/inbound/documents", "cik_x", allow={"10.1.2.40"}, log=lines.append)
    try:
        assert r.verify_request(None, ("10.1.2.40", 5000)) and r.verify_request(None, ("127.0.0.1", 5000))
        assert not r.verify_request(None, ("10.1.2.41", 5000)) and "10.1.2.41 refused" in lines[-1]
    finally:
        r.server_close()
    def listening(self):
        raise AssertionError("the relay started listening")
    monkeypatch.setattr(relay.Relay, "serve_forever", listening)
    monkeypatch.setenv("CODINGICT_KEY", "cik_x")
    assert relay.main(["mllp_relay.py", "https://codingict.example", "--listen", "0.0.0.0:0", "--no-check"]) == 1
    assert "--allow" in capsys.readouterr().err                                    # it did not start listening
    assert relay.main(["mllp_relay.py", "http://codingict.example"]) == 1 and "HTTPS" in capsys.readouterr().err
    monkeypatch.delenv("CODINGICT_KEY")
    assert relay.main(["mllp_relay.py", "https://codingict.example"]) == 1 and "CODINGICT_KEY" in capsys.readouterr().err
    assert relay._endpoint("10.1.2.3:2600") == ("10.1.2.3", 2600) and relay._endpoint(":2600") == ("127.0.0.1", 2600)
    assert relay._endpoint("10.1.2.3") == ("10.1.2.3", 2575)
    monkeypatch.setenv("CODINGICT_KEY", "cik_x")
    for not_an_address in ("his-server", "10.1.2.0/24", "10.1.2.40,ward-pc"):       # a name would never match a sender
        assert relay.main(["mllp_relay.py", "https://codingict.example", "--allow", not_an_address, "--no-check"]) == 1
        assert "--allow takes addresses" in capsys.readouterr().err
    assert relay.main(["mllp_relay.py", "https://codingict.example", "--listen", "127.0.0.1:notaport", "--no-check"]) == 1
    assert "not a port number" in capsys.readouterr().err
    with socket.socket() as taken:                                                 # the port is in use: said in one line
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        port = taken.getsockname()[1]
        assert relay.main(["mllp_relay.py", "https://codingict.example", "--listen", f"127.0.0.1:{port}", "--no-check"]) == 1
        assert f"cannot listen on 127.0.0.1:{port}" in capsys.readouterr().err


def test_a_sender_that_leaves_before_its_answer_is_noted_in_one_line(monkeypatch):
    monkeypatch.setattr(relay, "forward", lambda *a, **k: (200, {"status": "coded"}))
    lines: list[str] = []
    r = relay.Relay(("127.0.0.1", 0), "http://127.0.0.1:9/inbound/documents", "cik_x", log=lines.append)

    class Gone:
        """A connection that delivers one message and is closed by the time the answer is written."""
        def __init__(self):
            self.reads = [relay.frame(HL7), b""]

        def settimeout(self, _):
            pass

        def recv(self, _):
            return self.reads.pop(0)

        def sendall(self, _):
            raise BrokenPipeError("PID|1||SYN123")

    try:
        relay.Connection(Gone(), ("10.1.2.40", 40000), r)                          # runs the handler; must not raise
        assert len(lines) == 2 and lines[0].endswith("-> 200 AA coded")
        assert lines[1].endswith("10.1.2.40 - the sender closed the connection before the answer") and "SYN123" not in lines[1]
        assert r.slots.acquire(blocking=False)                                     # its place was given back
    finally:
        r.server_close()


def test_too_many_connections_at_once_and_an_endless_message_are_turned_away():
    lines: list[str] = []
    r = relay.Relay(("127.0.0.1", 0), "http://127.0.0.1:9/inbound/documents", "cik_x", log=lines.append, connections=1, idle=5)
    threading.Thread(target=r.serve_forever, daemon=True).start()
    def closed(sock: socket.socket) -> bool:
        """True when the other side has closed the connection, however the system reports it."""
        sock.settimeout(10)
        try:
            return sock.recv(10) == b""
        except ConnectionError:
            return True

    try:
        to = ("127.0.0.1", r.server_address[1])
        with socket.create_connection(to, timeout=10) as first:
            first.sendall(VT + b"MSH|^~\\&|held open")                              # holds the only place
            time.sleep(0.3)
            with socket.create_connection(to, timeout=10) as second:
                assert closed(second)                                               # turned away at once
            assert any("too many connections" in x for x in lines)
            try:
                first.sendall(b"x" * (relay.MAX_BYTES + 70_000))                    # and never ends its message
            except ConnectionError:
                pass                                                                # closed while still sending
            assert closed(first)
        assert any("larger than 2 MB" in x for x in lines)
    finally:
        r.shutdown(); r.server_close()


def test_the_relay_and_the_server_agree_on_the_limit_and_the_address():
    assert relay.MAX_BYTES == interop.MAX_BYTES and relay.DOOR == integrations.DOOR
    source = (ROOT / "ml" / "codingict" / "inbound_api.py").read_text()
    assert f'"{relay.EMPTY_BODY}: send the document itself as the body"' in source       # what check_key relies on
    text = (ROOT / "scripts" / "integration" / "mllp_relay.py").read_text()
    assert "import codingict" not in text and "from codingict" not in text                   # it runs on its own, where the product is not
