"""Ask a CodingICT server what became of the messages a system sent: an HTTPS GET with that system's own key.
Standard library only, so it runs anywhere Python does.

    export CODINGICT_KEY='cik_...'      # the key the messages were sent with; keep it out of the command line
    python3 scripts/integration/read_results.py https://your-site                    # the latest messages
    python3 scripts/integration/read_results.py https://your-site in-0123456789abcdef  # one message, as it stands now

A key reads the messages it sent itself and no others. The list says what happened when each arrived. One message
says how it stands now: the encounter's present status and, once a person or the flow has made the claim final, its
codes ("claim"). Until then there is no "claim": what was proposed on arrival is not a result. The note is never sent
back. Exit status: 0 answered, 1 refused or failed.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

RESULTS = "/inbound/messages"
LOCAL = {"localhost", "127.0.0.1", "::1"}
MESSAGE_ID = re.compile(r"in-[0-9a-f]{16}")


def address(base: str, message: str | None = None) -> str:
    """Where to ask on `base`. The key is only ever sent over HTTPS, or to this machine."""
    u = urllib.parse.urlsplit(base.rstrip("/"))
    if u.scheme not in ("https", "http") or not u.hostname:
        raise ValueError("give the site's address, for example https://your-site")
    if u.scheme == "http" and u.hostname not in LOCAL:
        raise ValueError("refusing to send the key without HTTPS; use https://")
    if message is not None and not MESSAGE_ID.fullmatch(message):
        raise ValueError('a message id looks like in-0123456789abcdef: the "id" of the reply when it was sent')
    return f"{u.scheme}://{u.netloc}{RESULTS}" + (f"/{message}" if message else "")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is not followed: urllib would repeat the request at the new address with the key in it."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_open = urllib.request.build_opener(_NoRedirect).open


def read(base: str, key: str, message: str | None = None, timeout: float = 60.0) -> tuple[int, dict]:
    req = urllib.request.Request(address(base, message), method="GET", headers={"Authorization": f"Bearer {key}"})
    try:
        with _open(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if 300 <= e.code < 400:
            to = urllib.parse.urlsplit(e.headers.get("Location") or "").netloc[:80] or "another address"
            return e.code, {"detail": f"the address redirects to {to}; nothing was sent there. Use the site's own address"}
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}")
        except ValueError:
            return e.code, {"detail": raw[:200].decode("utf-8", "replace")}


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        return 1
    key = os.environ.get("CODINGICT_KEY", "").strip()
    if not key:
        print("set CODINGICT_KEY to the key the messages were sent with", file=sys.stderr)
        return 1
    try:
        status, reply = read(argv[1], key, argv[2] if len(argv) == 3 else None)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(status, json.dumps(reply, indent=1))
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
