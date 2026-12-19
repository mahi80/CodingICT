"""Send one document to a CodingICT server the way a hospital's interface engine does: an HTTPS POST carrying the
sending system's own key. Standard library only, so it runs anywhere Python does.

    export CODINGICT_KEY='cik_...'      # made on the Connections page; keep it out of the command line and of files
    python3 scripts/integration/send_document.py https://your-site data/demo/interop/in_opd_note_hl7v2.hl7

The body is the document itself: an HL7 v2 message, a FHIR R4 resource or Bundle, or a C-CDA document. The server
answers with what it read and what the coding flow did. Sending the same file again returns the first answer with
"duplicate": true; nothing is coded twice. Exit status: 0 received, 1 refused or failed.

An interface engine does the same thing with an HTTP sender: method POST, this address, the header
`Authorization: Bearer <key>`, and the message as the body.

Scans and files (PDF, images, Word, text) go to the other address: see send_file.py.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

DOOR = "/inbound/documents"
LOCAL = {"localhost", "127.0.0.1", "::1"}


def address(base: str) -> str:
    """The door's address on `base`. The key is only ever sent over HTTPS, or to this machine."""
    u = urllib.parse.urlsplit(base.rstrip("/"))
    if u.scheme not in ("https", "http") or not u.hostname:
        raise ValueError("give the site's address, for example https://your-site")
    if u.scheme == "http" and u.hostname not in LOCAL:
        raise ValueError("refusing to send the key without HTTPS; use https://")
    return f"{u.scheme}://{u.netloc}{DOOR}"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is not followed. urllib would repeat the request at the new address with the key in it and
    without the document, and report that address's answer as if it were the server's. The server's own address answers
    directly, so a redirect means the address given is not the site's own."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_open = urllib.request.build_opener(_NoRedirect).open


def _redirected(e: urllib.error.HTTPError) -> dict:
    to = urllib.parse.urlsplit(e.headers.get("Location") or "").netloc[:80] or "another address"
    return {"detail": f"the address redirects to {to}; nothing was sent there. Use the site's own address"}


def send(base: str, document: bytes, key: str, fmt: str | None = None, timeout: float = 120.0) -> tuple[int, dict]:
    url = address(base) + (f"?format={urllib.parse.quote(fmt)}" if fmt else "")
    req = urllib.request.Request(url, data=document, method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/octet-stream"})
    try:
        with _open(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            return e.code, _redirected(e)
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}")
        except ValueError:
            return e.code, {"detail": raw[:200].decode("utf-8", "replace")}


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 4):
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        return 1
    key = os.environ.get("CODINGICT_KEY", "").strip()
    if not key:
        print("set CODINGICT_KEY to the key made on the Connections page", file=sys.stderr)
        return 1
    with open(argv[2], "rb") as f:
        status, reply = send(argv[1], f.read(), key, argv[3] if len(argv) == 4 else None)
    print(status, json.dumps(reply, indent=1))
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
