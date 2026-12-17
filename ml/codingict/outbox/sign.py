"""HMAC-SHA256 request signing with a timestamp and a replay window.

Header: X-CodingICT-Signature: t=<unix seconds>,v1=<hex hmac of "<t>.<body>">
The receiver checks the HMAC with the shared secret, rejects a timestamp outside the window, and rejects a
(t, signature) pair it has already seen inside the window.
"""
from __future__ import annotations

import hashlib
import hmac
import time

HEADER = "X-CodingICT-Signature"
WINDOW = 300


def sign(secret: str, body: bytes, ts: int | None = None) -> str:
    if not secret:
        raise ValueError("no signing secret configured")
    t = int(time.time() if ts is None else ts)
    mac = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={mac}"


class ReplayGuard:
    """Remembers signatures seen within the window (a receiver keeps one of these)."""

    def __init__(self, window: int = WINDOW):
        self.window, self.seen = window, {}

    def check_and_add(self, key: str, now: float) -> bool:
        self.seen = {k: t for k, t in self.seen.items() if now - t <= self.window}
        if key in self.seen:
            return False
        self.seen[key] = now
        return True


def verify(secret: str, body: bytes, header: str, now: float | None = None, window: int = WINDOW,
           guard: ReplayGuard | None = None) -> tuple[bool, str]:
    now = time.time() if now is None else now
    try:
        parts = dict(p.split("=", 1) for p in (header or "").split(","))
        t, got = int(parts["t"]), parts["v1"]
    except (ValueError, KeyError):
        return False, "malformed signature header"
    if abs(now - t) > window:
        return False, "timestamp outside the allowed window"
    want = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, got):
        return False, "signature does not match"
    if guard is not None and not guard.check_and_add(f"{t}:{got}", now):
        return False, "replayed request"
    return True, "ok"
