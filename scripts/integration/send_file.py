"""Send one scan or file to a CodingICT server the way a hospital's system does: an HTTPS POST carrying the sending
system's own key. Standard library only, so it runs anywhere Python does.

    export CODINGICT_KEY='cik_...'      # made on the Connections page; keep it out of the command line and of files
    python3 scripts/integration/send_file.py https://your-site discharge-summary.pdf

The body is the file itself: a PDF, an image (PNG, JPEG, TIFF), a Word file or plain text, up to 12 MB. Its name goes
in the X-File-Name header, percent-encoded. The server checks the file, reads it and files it with its patient, as an
upload on the Cases page is. It answers with what the file was and where it went, never with its text. Sending the
same file again returns the first answer with "duplicate": true; nothing is filed twice. Exit status: 0 received,
1 refused or failed.

Clinical documents sent as messages (HL7 v2, FHIR R4, C-CDA) go to the other address: see send_document.py.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

DOOR = "/inbound/files"
LOCAL = {"localhost", "127.0.0.1", "::1"}
MAX_BYTES = 12 * 1024 * 1024


def address(base: str) -> str:
    """The door's address on `base`. The key is only ever sent over HTTPS, or to this machine."""
    u = urllib.parse.urlsplit(base.rstrip("/"))
    if u.scheme not in ("https", "http") or not u.hostname:
        raise ValueError("give the site's address, for example https://your-site")
    if u.scheme == "http" and u.hostname not in LOCAL:
        raise ValueError("refusing to send the key without HTTPS; use https://")
    return f"{u.scheme}://{u.netloc}{DOOR}"


def request(base: str, data: bytes, key: str, name: str = "") -> urllib.request.Request:
    """The request as it goes out. Only the last part of a path is sent as the name."""
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/octet-stream"}
    shown = os.path.basename(name.replace("\\", "/"))
    if shown:
        headers["X-File-Name"] = urllib.parse.quote(shown, safe="")
    return urllib.request.Request(address(base), data=data, method="POST", headers=headers)


def send(base: str, data: bytes, key: str, name: str = "", timeout: float = 300.0) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(request(base, data, key, name), timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}")
        except ValueError:
            return e.code, {"detail": raw[:200].decode("utf-8", "replace")}


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        return 1
    key = os.environ.get("CODINGICT_KEY", "").strip()
    if not key:
        print("set CODINGICT_KEY to the key made on the Connections page", file=sys.stderr)
        return 1
    with open(argv[2], "rb") as f:
        data = f.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        print("the file is larger than 12 MB; the server would refuse it", file=sys.stderr)
        return 1
    status, reply = send(argv[1], data, key, argv[2])
    print(status, json.dumps(reply, indent=1))
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
