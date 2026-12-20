"""Uploads through the built web app arrive whole or are refused; none is passed on with its end missing. A file's
name travels in a header, so that it is in no address. And a caller with no sign-in and no key is answered before
the body it announces has arrived: nothing of it is taken into memory.

For a path behind the gate (web/proxy.ts), Next.js takes the request body into memory before any route code runs,
waits for it to end, and passes on only its first part as if that were all of it (web/lib/body.ts). The paths that
take uploads are therefore outside the gate. Only the built app shows whether that holds, so this runs against
`next start` in front of the real API, beside scripts/smoke_web.py: once with AUTH_DISABLED=1 (--app-url) and once
with sign-in on and nobody signed in (--signed-out-url). Standard library only.

  python scripts/smoke_uploads.py --app-url http://127.0.0.1:3101 --signed-out-url http://127.0.0.1:3100
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import socket
import sys
import urllib.parse

MIB = 1024 * 1024
API_LIMIT = 12 * MIB                    # ml/codingict/intake.py MAX_BYTES
WEB_LIMIT = 13 * MIB                    # web/lib/limits.ts MAX_UPLOAD
API_SAYS = "file too large"             # ml/codingict/ingest_api.py: the API saw more than API_LIMIT bytes
WEB_SAYS = "The file is too large."     # web/app/api/[...path]/route.ts: refused before the API was asked
DOOR_SAYS = "document is larger than 2 MB"
FILE_DOOR_SAYS = "file is larger than 12 MB"
NO_KEY = "cik_default_000000000000_" + "0" * 48    # shaped like a key; no server made it
REFUSED = "missing or invalid integration key"


def answered_early(base: str, path: str, announced: int, headers: dict | None = None, wait: float = 15.0) -> tuple[int, str]:
    """Announce a body of `announced` bytes, send only its first 64 KB, and wait. Returns (status, how long the
    answer took in words), or (0, why) when no answer came while the rest of the body was still unsent. A server
    that takes the body in before it looks at who is asking gives no answer here."""
    u = urllib.parse.urlsplit(base)
    s = socket.create_connection((u.hostname, u.port or 80), timeout=wait)
    try:
        head = [f"POST {path} HTTP/1.1", f"Host: {u.hostname}:{u.port or 80}", "Content-Type: application/octet-stream",
                f"Content-Length: {announced}", "Connection: close"] + [f"{k}: {v}" for k, v in (headers or {}).items()]
        s.sendall(("\r\n".join(head) + "\r\n\r\n").encode() + b"x" * 65536)
        try:
            first = s.recv(64)
        except socket.timeout:
            return 0, f"no answer within {wait:.0f} s"
        except OSError as e:
            return 0, f"connection closed ({type(e).__name__})"
        if not first.startswith(b"HTTP/1.1 "):
            return 0, f"not an HTTP answer: {first[:20]!r}"
        return int(first[9:12]), "answered"
    finally:
        s.close()


def call(base: str, method: str, path: str, data: bytes = b"", chunked: bool = False, headers: dict | None = None) -> tuple[int, dict]:
    """One request; returns (status, the reply as JSON). A server may close the connection on a body it has already
    refused; that is reported as status 0."""
    u = urllib.parse.urlsplit(base)
    conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=180)
    h = {"content-type": "application/octet-stream", **(headers or {})}
    try:
        if chunked:      # no Content-Length: the server learns the size only by reading
            conn.request(method, path, body=(data[i:i + 65536] for i in range(0, len(data), 65536)), headers=h, encode_chunked=True)
        else:
            conn.request(method, path, body=data or None, headers=h)
        r = conn.getresponse()
        raw = r.read()
    except (BrokenPipeError, ConnectionResetError) as e:
        return 0, {"detail": f"connection closed ({type(e).__name__})"}
    finally:
        conn.close()
    try:
        j = json.loads(raw)
        return r.status, j if isinstance(j, dict) else {"detail": str(j)[:120]}
    except ValueError:
        return r.status, {"detail": raw[:120].decode("utf-8", "replace")}


def post(base: str, path: str, size: int, chunked: bool = False, headers: dict | None = None) -> tuple[int, str]:
    """POST `size` random bytes; returns (status, the reply's detail)."""
    status, reply = call(base, "POST", path, os.urandom(size), chunked, headers)
    return status, str(reply.get("detail"))


def smoke_file_door(base: str, wrong: list[str]) -> None:
    """A file of 11 MB from a sending system reaches the API whole. It is a file the API refuses for its type, so
    nothing is read or filed; the record of what the system sent then says how many bytes arrived, and their hash."""
    status, made = call(base, "POST", "/api/connections/keys", json.dumps({"name": "Upload smoke test"}).encode(),
                        headers={"content-type": "application/json"})
    if status != 200 or not str(made.get("key", "")).startswith("cik_"):
        wrong.append(f"could not make a key for the file door: HTTP {status} {made.get('detail')!r}")
        return
    auth = {"Authorization": f"Bearer {made['key']}", "X-File-Name": "smoke.bin"}
    try:
        # The limits at the door hold for a system the server knows (a key it does not know is refused first).
        for chunked in (False, True):
            got = post(base, "/inbound/documents", 2_000_001, chunked, auth)
            if got != (413, DOOR_SAYS):
                wrong.append(f"a document over 2 MB{' sent in chunks' if chunked else ''} must be refused at the door "
                             f"for other systems: HTTP {got[0]} {got[1]!r}")
        for chunked in (False, True):
            how = " sent in chunks" if chunked else ""
            data = b"\0" + os.urandom(11 * MIB - 1)             # no type the intake knows: refused once it is all there
            status, reply = call(base, "POST", "/inbound/files", data, chunked, auth)
            _, log = call(base, "GET", "/api/connections/received?limit=5")
            row = next((m for m in log.get("messages") or [] if m.get("id") == reply.get("id")), {})
            if (status, reply.get("status")) != (422, "rejected") or row.get("bytes") != len(data) \
                    or row.get("sha256") != hashlib.sha256(data).hexdigest():
                wrong.append(f"a file of 11 MB{how} from a sending system must reach the API whole: HTTP {status} "
                             f"{reply.get('status') or reply.get('detail')!r}, {row.get('bytes')} of {len(data)} bytes recorded")
            got = post(base, "/inbound/files", API_LIMIT + 1, chunked, auth)
            if got != (413, FILE_DOOR_SAYS):
                wrong.append(f"a file of 12 MB and one byte{how} from a sending system must be refused: HTTP {got[0]} {got[1]!r}")
    finally:
        call(base, "POST", f"/api/connections/keys/{made.get('id')}/revoke")


def smoke_uploads(base: str) -> list[str]:
    """Returns what went wrong; empty when every upload arrived whole or was refused."""
    wrong: list[str] = []
    upload = "/api/ingest/document?filename=smoke.bin"

    def expect(what: str, got: tuple[int, str], status: int, detail: str) -> None:
        if got != (status, detail):
            wrong.append(f"{what}: expected HTTP {status} {detail!r}, got HTTP {got[0]} {got[1]!r}")

    for chunked in (False, True):
        how = " sent in chunks" if chunked else ""
        # One byte over the API's limit and under the web service's: only the API can refuse it, and it refuses only
        # when it received every byte. If the end were dropped on the way, the API would be handed about 10 MB of
        # bytes and would answer something else.
        expect(f"a file of 12 MB and one byte{how} must reach the API whole",
               post(base, upload, API_LIMIT + 1, chunked), 413, API_SAYS)
        expect(f"a file of 13 MB and one byte{how} must be refused by the web service",
               post(base, upload, WEB_LIMIT + 1, chunked), 413, WEB_SAYS)
        expect(f"a file of 17 MB{how} must be refused, not cut",
               post(base, upload, 17 * MIB, chunked), 413, WEB_SAYS)
        # A key the server does not know is refused whatever comes with it: the body is not what decides.
        expect(f"a document over 2 MB{how} with a key the server does not know must be refused for the key",
               post(base, "/inbound/documents", 2_000_001, chunked, {"Authorization": f"Bearer {NO_KEY}"}), 401, REFUSED)
    smoke_file_door(base, wrong)
    smoke_no_body_before_the_caller_is_known(base, None, wrong)
    # A person's upload names its file in a header, not in the address, and the web service passes that header on.
    # Only the name says these rows are a CSV, and the API refuses a CSV here: so a refusal shows the name arrived.
    status, reply = call(base, "POST", "/api/intake/document", b"note,id\nstable,1\n", headers={"X-File-Name": "rows.csv"})
    if status != 422 or "CSV" not in str(reply.get("detail")):
        wrong.append(f"an upload's file name must reach the API in its header: HTTP {status} {reply.get('detail')!r}")
    return wrong


def smoke_no_body_before_the_caller_is_known(base: str | None, signed_out: str | None, wrong: list[str]) -> None:
    """Whoever may not send is told so before the body arrives. `base` is the app with sign-in off (the door for
    other systems needs no sign-in); `signed_out` is the app with sign-in on and nobody signed in."""
    cases = []
    if base:
        cases += [(base, "/inbound/files", 12 * MIB, {}, "a file with no key"),
                  (base, "/inbound/files", 12 * MIB, {"Authorization": f"Bearer {NO_KEY}"}, "a file with a key the server does not know"),
                  (base, "/inbound/documents", 2_000_000, {"Authorization": f"Bearer {NO_KEY}"}, "a document with a key the server does not know")]
    if signed_out:
        cases += [(signed_out, "/api/ingest/document", 12 * MIB, {}, "an upload with no sign-in"),
                  (signed_out, "/api/intake/document", 12 * MIB, {}, "a bill with no sign-in"),
                  (signed_out, "/inbound/files", 12 * MIB, {"Authorization": f"Bearer {NO_KEY}"}, "a file with a key the server does not know (sign-in on)")]
    for url, path, size, headers, what in cases:
        status, how = answered_early(url, path, size, headers)
        if status != 401:
            wrong.append(f"{what} must be refused (401) before its body has arrived: {path} gave "
                         f"{'HTTP ' + str(status) if status else how}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-url", default="http://127.0.0.1:3101")
    ap.add_argument("--signed-out-url", default="", help="the same build with sign-in on and nobody signed in")
    args = ap.parse_args()
    wrong = smoke_uploads(args.app_url.rstrip("/"))
    if args.signed_out_url:
        smoke_no_body_before_the_caller_is_known(None, args.signed_out_url.rstrip("/"), wrong)
    for w in wrong:
        print(f"FAIL uploads: {w}", file=sys.stderr)
    if not wrong:
        print("PASS uploads: a file over 10 MB reaches the API whole, from a person and from a sending system; one "
              "over a limit is refused, with or without a declared length; a file's name travels in a header; a "
              "caller with no key" + (" or no sign-in" if args.signed_out_url else "") + " is refused before its body arrives")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
