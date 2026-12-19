"""Let a hospital system that speaks HL7 v2 over MLLP send to a CodingICT server.

Many hospital systems cannot post over HTTPS. They send HL7 v2 messages over a plain TCP connection, framed with the
Minimal Lower Layer Protocol (MLLP), and wait for an HL7 acknowledgement. This relay runs inside the hospital network,
next to that system. It listens for MLLP, posts each message to the server over HTTPS with the hospital's own key, and
answers the sender with an acknowledgement that says what the server did. Standard library only, so it runs anywhere
Python 3.8 or later does.

    export CODINGICT_KEY='cik_...'      # made on the Connections page; keep it out of the command line
    python3 scripts/integration/mllp_relay.py https://your-site
    python3 scripts/integration/mllp_relay.py https://your-site --listen 10.1.2.3:2575 --allow 10.1.2.40

It listens on this machine only (127.0.0.1:2575) unless told otherwise. To listen on a network address it must be
told which machines may send (--allow), because whatever reaches it is sent on with the hospital's key. MLLP itself
has no password and no encryption: between the sender and this relay the message travels as it does on any MLLP
link, so keep the two on the same machine or on the same protected network. From the relay to the server it is HTTPS.

To try it without a hospital system, from another terminal on the same machine:

    python3 scripts/integration/mllp_relay.py --send note.hl7 --to 127.0.0.1:2575

What the sender is told (MSA-1 of the acknowledgement; MSA-3 says the same in words):
  AA  the server has the message. MSA-3 says what it did with it: "coded", or "not coded:" and the reason (an
      inpatient or emergency note, or no note text), in which case a person must handle that document. Either way,
      do not send it again.
  AR  the message itself was refused: not a message the server reads (it reads MDM T02, T04, T06, T08, T10 and
      ORU R01), or larger than 2 MB. Sending the same message again gets the same answer, so send only those types
      to this relay: some sending systems stop their queue at a refused message.
  AE  it could not be delivered this time: the server is busy or cannot be reached, or the key was refused. Send it
      again later. A message sent again must be the same bytes: then it is only ever coded once.

Acknowledgements are in HL7's original mode (AA, AE, AR), one for each message, on the connection it came on.

What the relay keeps: nothing. A message is held in memory until the server has answered, and is never written to
disk or to the log. The log has one line per message: the time, the sender's address, the message's own control id
(MSH-10), its size, and the answer. If the relay is stopped while a message is on its way, the sender gets no
acknowledgement and sends again.

Set the sending system's wait for an acknowledgement to a minute or more: the server codes the note before it
answers. A sender that gives up earlier and sends again does no harm. An outgoing proxy is taken from HTTPS_PROXY.
"""
from __future__ import annotations

import argparse
import ipaddress
import itertools
import json
import os
import socket
import socketserver
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

DOOR = "/inbound/documents"
LOCAL = {"localhost", "127.0.0.1", "::1"}
MAX_BYTES = 2_000_000            # the server's own limit for one document
START, END, AFTER_END = b"\x0b", b"\x1c", b"\x0d"       # MLLP: <VT> message <FS><CR>
EMPTY_BODY = "the body is empty"                         # how the server answers a valid key that sent nothing
_ids = itertools.count(1)


class TooLarge(ValueError):
    """A frame grew past MAX_BYTES without ending: the connection is closed, since its end can no longer be found."""


# --------------------------------------------------------------------------- MLLP framing
def frames(buffer: bytearray) -> list[bytes]:
    """Take every complete message out of `buffer`, leaving an unfinished one in it for the next read.

    A message starts at <VT> and ends at <FS>. Bytes between messages (the <CR> after <FS>, stray line ends) are
    dropped. A second <VT> before the <FS> means the sender started over: what came before it is dropped."""
    out: list[bytes] = []
    while True:
        start = buffer.find(START)
        if start < 0:
            buffer.clear()                       # nothing but noise between messages
            return out
        end = buffer.find(END, start + 1)
        if end < 0:
            del buffer[:start]                   # keep the unfinished message, drop what preceded it
            if len(buffer) > MAX_BYTES + 1:
                raise TooLarge(f"a message is larger than {MAX_BYTES // 1_000_000} MB")
            return out
        restart = buffer.rfind(START, start, end)
        out.append(bytes(buffer[restart + 1:end]))
        del buffer[:end + 1]


def frame(message: bytes) -> bytes:
    return START + message + END + AFTER_END


# --------------------------------------------------------------------------- the acknowledgement
def header(message: bytes) -> dict | None:
    """What an acknowledgement needs from the message's MSH segment; None when it is not an HL7 v2 message."""
    head = message.lstrip(b"\xef\xbb\xbf\r\n \t")
    if not head.startswith(b"MSH") or len(head) < 9:
        return None
    sep = head[3:4]
    if not 32 < sep[0] < 127 or sep.isalnum():       # MSH-1 is one printable character that is no letter or digit
        return None
    f = head[:4096].replace(b"\n", b"\r").split(b"\r", 1)[0].split(sep)      # f[1] is MSH-2, so f[n - 1] is MSH-n
    get = lambda n: f[n - 1] if len(f) >= n else b""
    return {"sep": sep, "enc": get(2) or b"^~\\&", "sending_app": get(3), "sending_facility": get(4),
            "receiving_app": get(5), "receiving_facility": get(6), "type": get(9), "control_id": get(10),
            "processing": get(11) or b"P", "version": get(12) or b"2.5"}


def _plain(text: str, forbidden: bytes, limit: int = 80) -> bytes:
    """Text fit for one HL7 field: printable ASCII, none of the message's own separators, no longer than `limit`."""
    drop = set(forbidden.decode("latin-1"))
    return "".join(" " if (c in drop or not 32 <= ord(c) < 127) else c for c in text)[:limit].strip().encode("ascii")


def ack(message: bytes, code: str, text: str, now: float | None = None) -> bytes:
    """The acknowledgement for `message`: `code` is AA, AE or AR, `text` says why in a few words (MSA-3). The sender
    and receiver of the message change places, and MSA-2 carries the message's own control id back."""
    m = header(message) or {"sep": b"|", "enc": b"^~\\&", "sending_app": b"", "sending_facility": b"", "receiving_app": b"",
                            "receiving_facility": b"", "type": b"", "control_id": b"", "processing": b"P", "version": b"2.5"}
    sep, comp = m["sep"], m["enc"][:1] or b"^"
    kind = m["type"].split(comp)
    ack_type = b"ACK" + (comp + kind[1] + comp + b"ACK" if len(kind) > 1 and kind[1] else b"")
    stamp = time.strftime("%Y%m%d%H%M%S", time.localtime(now)).encode()
    own_id = b"CR" + str(int((now or time.time()) * 1000) % 10 ** 12).encode() + str(next(_ids) % 1000).zfill(3).encode()
    msh = sep.join([b"MSH", m["enc"], m["receiving_app"], m["receiving_facility"], m["sending_app"], m["sending_facility"],
                    stamp, b"", ack_type, own_id, m["processing"], m["version"]])
    msa = sep.join([b"MSA", code.encode("ascii"), m["control_id"], _plain(text, sep + m["enc"])])
    return msh + b"\r" + msa + b"\r"


# --------------------------------------------------------------------------- the HTTPS leg
def address(base: str) -> str:
    """The door's address on `base`. The key is only ever sent over HTTPS, or to this machine."""
    u = urllib.parse.urlsplit(base.rstrip("/"))
    if u.scheme not in ("https", "http") or not u.hostname:
        raise ValueError("give the site's address, for example https://your-site")
    if u.scheme == "http" and u.hostname not in LOCAL:
        raise ValueError("refusing to send the key without HTTPS; use https://")
    return f"{u.scheme}://{u.netloc}{DOOR}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is not followed: urllib would send the key on to wherever the redirect points. The server's own
    address answers directly, so a redirect means the address is wrong, and it is reported as an answer of 30x."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_open = urllib.request.build_opener(_NoRedirect).open


def forward(door: str, key: str, message: bytes, timeout: float = 55.0) -> tuple[int, dict]:
    """POST one message to the server. Returns (HTTP status, the reply); status 0 when the server gave no answer."""
    req = urllib.request.Request(door + "?format=hl7v2", data=message, method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/hl7-v2"})
    try:
        with _open(req, timeout=timeout) as r:
            status, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    except (urllib.error.URLError, OSError) as e:          # refused, unreachable, timed out, TLS failure
        return 0, {"detail": type(getattr(e, "reason", e)).__name__}
    try:
        reply = json.loads(raw or b"{}")
    except ValueError:
        reply = {}
    return status, reply if isinstance(reply, dict) else {}


def decide(status: int, reply: dict) -> tuple[str, str, str]:
    """(MSA-1, the words for MSA-3, the words for the log) for the server's answer. The top of this file says what
    each code means. The log gets the relay's own words only: a reason written by the server may quote the message."""
    if status == 200:
        before = " (received before)" if reply.get("duplicate") else ""
        outcome = str(reply.get("status"))
        if outcome == "coded":
            return "AA", "coded" + before, "coded" + before
        if outcome == "route_to_person":           # the server has it and will not code it: a person must
            why = str(reply.get("reason") or "a person must handle this document")
            return "AA", "not coded: " + why, "received, not coded" + before
        return "AA", "received" + before, "received" + before
    if status in (413, 422):
        why = str(reply.get("reason") or reply.get("detail") or "not a document the server reads")
        return "AR", "refused: " + why, "refused"
    if 300 <= status < 400:
        why = f"the address given for the server redirects elsewhere ({status}); use the site's own address"
    else:
        why = {0: "the server could not be reached", 401: "the key was refused", 429: "too many messages a minute",
               409: "the server is still working on this message"}.get(status, f"the server answered {status}")
    return "AE", "not delivered, send it again later: " + why, "not delivered, send it again later: " + why


def check_key(door: str, key: str, timeout: float = 20.0) -> str | None:
    """Ask the server whether it knows the key, without sending a message: a known key that sends an empty body is
    told the body is empty, and no message is recorded. Returns what is wrong, or None when the key was accepted."""
    status, reply = forward(door, key, b"", timeout)
    if status == 422 and EMPTY_BODY in str(reply.get("detail")):
        return None
    if status == 401:
        return "the server refused the key: make one on the Connections page and set CODINGICT_KEY to it"
    if status == 0:
        return f"the server could not be reached ({reply.get('detail')})"
    if 300 <= status < 400:
        return f"the address redirects elsewhere ({status}): give the site's own address. The key was not sent on"
    return f"the server answered {status} to a test of the key"


# --------------------------------------------------------------------------- the listener
class Relay(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, listen: tuple[str, int], door: str, key: str, allow: set[str] | None = None, timeout: float = 55.0,
                 idle: float = 300.0, connections: int = 8, log=None):
        self.door, self.key, self.timeout, self.idle = door, key, timeout, idle
        self.allow = set(allow or ()) | {"127.0.0.1", "::1"}
        self.slots = threading.BoundedSemaphore(connections)
        self.log = log or (lambda line: print(line, file=sys.stderr, flush=True))
        super().__init__(listen, Connection)

    def verify_request(self, request, client_address) -> bool:
        """Only the machines named with --allow, and this machine, may send."""
        if client_address[0] not in self.allow:
            self.log(f"{_now()} {client_address[0]} refused: not an allowed sender")
            return False
        return True


class Connection(socketserver.BaseRequestHandler):
    """One sender's connection: any number of messages, one after another, each answered before the next is read."""

    def handle(self) -> None:
        relay: Relay = self.server  # type: ignore[assignment]
        peer = self.client_address[0]
        if not relay.slots.acquire(blocking=False):
            relay.log(f"{_now()} {peer} refused: too many connections at once")
            return
        try:
            self.request.settimeout(relay.idle)
            buffer = bytearray()
            while True:
                try:
                    chunk = self.request.recv(65536)
                except OSError:          # idle for too long, or the sender went away
                    return
                if not chunk:
                    return
                buffer += chunk
                try:
                    messages = frames(buffer)
                except TooLarge as e:
                    relay.log(f"{_now()} {peer} - closed: {e}")
                    return
                for message in messages:
                    try:
                        reply = self.answer(relay, peer, message)
                    except Exception as e:  # noqa: BLE001  the sender must still get an answer, and the log no message
                        relay.log(f"{_now()} {peer} - {len(message)}B -> relay error ({type(e).__name__}) AE")
                        reply = ack(message, "AE", "not delivered, send it again later: the relay had a problem")
                    try:
                        self.request.sendall(frame(reply))
                    except OSError:      # the sender went away before its answer; it will send the message again
                        relay.log(f"{_now()} {peer} - the sender closed the connection before the answer")
                        return
        finally:
            relay.slots.release()

    @staticmethod
    def answer(relay: Relay, peer: str, message: bytes) -> bytes:
        m = header(message)
        if m is None:
            code, text, said, status = "AR", "refused: not an HL7 v2 message (no MSH segment)", "refused", "-"
        elif len(message) > MAX_BYTES:
            code, text, said, status = "AR", f"refused: larger than {MAX_BYTES // 1_000_000} MB", "refused", "-"
        else:
            http, reply = forward(relay.door, relay.key, message, relay.timeout)
            code, text, said = decide(http, reply)
            status = str(http or "no answer")
        control = _plain((m or {}).get("control_id", b"").decode("latin-1"), b"", 40).decode() or "-"
        relay.log(f"{_now()} {peer} {control} {len(message)}B -> {status} {code} {said}")
        return ack(message, code, text)


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _endpoint(text: str, default_port: int = 2575) -> tuple[str, int]:
    """'10.1.2.3:2575', '10.1.2.3' or ':2575' as (address, port). IPv4 addresses and host names."""
    host, _, port = text.strip().rpartition(":") if ":" in text else (text.strip(), "", "")
    if port and not port.isdigit():
        raise ValueError(f"not a port number: {port}")
    return host or "127.0.0.1", int(port) if port else default_port


# --------------------------------------------------------------------------- a sender, to try the relay
def send(to: tuple[str, int], message: bytes, timeout: float = 90.0) -> bytes:
    """Send one message over MLLP and return the acknowledgement, as a hospital system would."""
    with socket.create_connection(to, timeout=timeout) as s:
        s.sendall(frame(message))
        buffer = bytearray()
        while True:
            chunk = s.recv(65536)
            if not chunk:
                raise ConnectionError("the connection closed before an acknowledgement came")
            buffer += chunk
            got = frames(buffer)
            if got:
                return got[0]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="Relay HL7 v2 messages from MLLP to a CodingICT server over HTTPS.")
    ap.add_argument("site", nargs="?", help="the server's address, for example https://your-site")
    ap.add_argument("--listen", default="127.0.0.1:2575", help="address and port to listen on (default 127.0.0.1:2575)")
    ap.add_argument("--allow", default="", help="addresses of the machines that may send, separated by commas")
    ap.add_argument("--timeout", type=float, default=55.0, help="seconds to wait for the server's answer (default 55)")
    ap.add_argument("--idle", type=float, default=300.0, help="seconds a silent connection is kept open (default 300)")
    ap.add_argument("--connections", type=int, default=8, help="senders connected at the same time (default 8)")
    ap.add_argument("--no-check", action="store_true", help="do not test the key when starting")
    ap.add_argument("--send", metavar="FILE", help="send one HL7 v2 file over MLLP and print the acknowledgement")
    ap.add_argument("--to", default="127.0.0.1:2575", help="with --send: where the relay listens")
    a = ap.parse_args(argv[1:])

    if a.send:
        with open(a.send, "rb") as f:
            message = f.read().replace(b"\r\n", b"\r").replace(b"\n", b"\r")     # a file saved by an editor has line feeds
        reply = send(_endpoint(a.to), message)
        print(reply.replace(b"\r", b"\n").decode("latin-1").strip())
        return 0 if b"\rMSA" + (header(reply) or {"sep": b"|"})["sep"] + b"AA" in b"\r" + reply else 1

    if not a.site:
        ap.print_usage(sys.stderr)
        return 1
    key = os.environ.get("CODINGICT_KEY", "").strip()
    if not key:
        print("set CODINGICT_KEY to the key made on the Connections page", file=sys.stderr)
        return 1
    try:
        door = address(a.site)
        listen = _endpoint(a.listen)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    allow = {x.strip() for x in a.allow.split(",") if x.strip()}
    for one in sorted(allow):
        try:
            ipaddress.ip_address(one)
        except ValueError:
            print(f"--allow takes addresses such as 10.1.2.40, not names or ranges: {one}", file=sys.stderr)
            return 1
    if listen[0] not in LOCAL and not allow:
        print("to listen on a network address, name the machines that may send with --allow: whatever reaches this "
              "relay is sent on with your key", file=sys.stderr)
        return 1
    if not a.no_check:
        wrong = check_key(door, key)
        if wrong:
            print(wrong, file=sys.stderr)
            return 1
    try:
        relay = Relay(listen, door, key, allow, a.timeout, a.idle, max(1, a.connections))
    except OSError as e:                     # the port is taken, or the address is not this machine's
        print(f"cannot listen on {a.listen}: {e.strerror or e}", file=sys.stderr)
        return 1
    with relay:
        print(f"listening for MLLP on {listen[0]}:{relay.server_address[1]}, sending to {door}", file=sys.stderr, flush=True)
        try:
            relay.serve_forever()
        except KeyboardInterrupt:
            print("stopped", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
