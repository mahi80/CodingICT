"""Uploads through the built web app arrive whole or are refused; none is passed on with its end missing.

Next.js keeps only the first part of a large request body and passes the request on as if that were all of it
(web/lib/body.ts). Only the built app shows whether that happens, so this runs against `next start` with
AUTH_DISABLED=1 in front of the real API, beside scripts/smoke_web.py. Standard library only.

  python scripts/smoke_uploads.py --app-url http://127.0.0.1:3101
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import urllib.parse

MIB = 1024 * 1024
API_LIMIT = 12 * MIB                    # ml/codingict/intake.py MAX_BYTES
WEB_LIMIT = 13 * MIB                    # web/lib/limits.ts MAX_UPLOAD
KEPT_BY_NEXT = 16 * MIB                 # web/lib/limits.ts PROXY_BODY_LIMIT
API_SAYS = "file too large"             # ml/codingict/ingest_api.py: the API saw more than API_LIMIT bytes
WEB_SAYS = "The file is too large."     # web/app/api/[...path]/route.ts: refused before the API was asked
DOOR_SAYS = "document is larger than 2 MB"
NO_KEY = "cik_default_000000000000_" + "0" * 48    # shaped like a key; no server made it


def post(base: str, path: str, size: int, chunked: bool = False, headers: dict | None = None) -> tuple[int, str]:
    """POST `size` random bytes; returns (status, the reply's detail). A server may close the connection on a body it
    has already refused; that is reported as status 0."""
    u = urllib.parse.urlsplit(base)
    conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=180)
    data = os.urandom(size)
    h = {"content-type": "application/octet-stream", **(headers or {})}
    try:
        if chunked:      # no Content-Length: the server learns the size only by reading
            conn.request("POST", path, body=(data[i:i + 65536] for i in range(0, size, 65536)), headers=h, encode_chunked=True)
        else:
            conn.request("POST", path, body=data, headers=h)
        r = conn.getresponse()
        raw = r.read()
    except (BrokenPipeError, ConnectionResetError) as e:
        return 0, f"connection closed ({type(e).__name__})"
    finally:
        conn.close()
    try:
        return r.status, str(json.loads(raw).get("detail"))
    except (ValueError, AttributeError):
        return r.status, raw[:120].decode("utf-8", "replace")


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
        # Longer than Next.js keeps: it must be refused, not passed on with its end missing.
        expect(f"a file of 17 MB{how} must be refused, not cut",
               post(base, upload, KEPT_BY_NEXT + MIB, chunked), 413, WEB_SAYS)
        expect(f"a document over 2 MB{how} must be refused at the door for other systems",
               post(base, "/inbound/documents", 2_000_001, chunked, {"Authorization": f"Bearer {NO_KEY}"}), 413, DOOR_SAYS)
    return wrong


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-url", default="http://127.0.0.1:3101")
    wrong = smoke_uploads(ap.parse_args().app_url.rstrip("/"))
    for w in wrong:
        print(f"FAIL uploads: {w}", file=sys.stderr)
    if not wrong:
        print("PASS uploads: a file over 10 MB reaches the API whole, and one over a limit is refused, with or "
              "without a declared length")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
