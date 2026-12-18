"""A stand-in for a billing system: it receives the claims a CodingICT server sends, checks that each one really came
from that server, and lists them. Standard library only. Use it to try the outgoing connection before pointing the
server at your real billing system, and as a worked example of what a receiver has to check.

    export OUTBOX_SIGNING_SECRET='...'      # the same secret the server has
    python3 scripts/integration/receive_claims.py 8787            # listens on this machine only

Then, on the server: BILLING_WEBHOOK_URL=http://localhost:8787/claims (a real receiver must be https).

What a receiver must do, and this one does:
- check X-CodingICT-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "<t>.<body>" with the shared secret>;
- refuse a timestamp more than five minutes off, and a signature it has already seen (a replay);
- treat Idempotency-Key as the claim's identity: the same key again is the same claim, acknowledged and kept once;
- answer 2xx only when the claim is safely kept. The server tries again on 408, 425, 429, 5xx and on no answer.

GET /claims lists what arrived (codes only; this stand-in keeps nothing on disk).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HEADER = "X-CodingICT-Signature"
WINDOW = 300
MAX_BYTES = 1_000_000


def verify(secret: str, body: bytes, header: str | None, now: float, seen: dict[str, float]) -> tuple[bool, str]:
    """(ok, why). `seen` remembers signatures inside the window so that a captured request cannot be played again."""
    try:
        parts = dict(p.split("=", 1) for p in (header or "").split(","))
        t, got = int(parts["t"]), parts["v1"]
    except (ValueError, KeyError):
        return False, "malformed signature header"
    if abs(now - t) > WINDOW:
        return False, "timestamp outside the allowed window"
    want = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, got):
        return False, "signature does not match"
    for k in [k for k, at in seen.items() if now - at > WINDOW]:
        del seen[k]
    if f"{t}:{got}" in seen:
        return False, "replayed request"
    seen[f"{t}:{got}"] = now
    return True, "ok"


class Receiver:
    def __init__(self, secret: str):
        if not secret:
            raise ValueError("OUTBOX_SIGNING_SECRET is not set: a receiver that cannot check signatures must not accept claims")
        self.secret, self.seen, self.claims, self.lock = secret, {}, {}, threading.Lock()

    def take(self, body: bytes, signature: str | None, key: str | None, now: float | None = None) -> tuple[int, dict]:
        now = time.time() if now is None else now
        with self.lock:
            ok, why = verify(self.secret, body, signature, now, self.seen)
            if not ok:
                return 401, {"accepted": False, "reason": why}
            if not key:
                return 400, {"accepted": False, "reason": "no Idempotency-Key"}
            try:
                claim = json.loads(body)
            except ValueError:
                return 400, {"accepted": False, "reason": "the body is not JSON"}
            again = key in self.claims
            if not again:
                self.claims[key] = {"received": now, "encounter_id": claim.get("encounter_id"),
                                    "codes": [c.get("code") if isinstance(c, dict) else c for c in claim.get("icd10") or []],
                                    "em": (claim.get("em") or {}).get("code") if isinstance(claim.get("em"), dict) else claim.get("em")}
            return 200, {"accepted": True, "duplicate": again}

    def listing(self) -> dict:
        with self.lock:
            return {"claims": sorted(self.claims.values(), key=lambda c: c["received"]), "count": len(self.claims)}


def handler(rx: Receiver, quiet: bool = False):
    class H(BaseHTTPRequestHandler):
        def _reply(self, status: int, payload: dict) -> None:
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            if self.path.split("?")[0] != "/claims" or n > MAX_BYTES:
                return self._reply(404 if n <= MAX_BYTES else 413, {"accepted": False})
            status, out = rx.take(self.rfile.read(n), self.headers.get(HEADER), self.headers.get("Idempotency-Key"))
            if not quiet:
                print(f"{time.strftime('%H:%M:%S')}  {status}  {out}", flush=True)
            self._reply(status, out)

        def do_GET(self):
            self._reply(200, rx.listing()) if self.path.split("?")[0] == "/claims" else self._reply(404, {})

        def log_message(self, *a):  # the lines above are the log; no request bodies are printed
            pass
    return H


def serve(port: int, secret: str, host: str = "127.0.0.1", quiet: bool = False) -> tuple[ThreadingHTTPServer, Receiver]:
    rx = Receiver(secret)
    return ThreadingHTTPServer((host, port), handler(rx, quiet)), rx


if __name__ == "__main__":
    server, _ = serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8787, os.environ.get("OUTBOX_SIGNING_SECRET", ""))
    print(f"waiting for claims on http://127.0.0.1:{server.server_port}/claims (this machine only)", flush=True)
    server.serve_forever()
