"""Send due outbox messages once. Call it from a loop, a scheduled job or the admin endpoint.

2xx -> acknowledged. 408, 425, 429 and 5xx or a network error -> retry with exponential backoff (capped), and after
`max_attempts` -> dead. Any other 4xx -> dead at once (the receiver rejected the content; retrying will not help).
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

from .sign import HEADER, sign

RETRYABLE = {408, 425, 429}


def http_post(url: str, body: bytes, headers: dict, timeout: float = 10.0) -> int:
    req = urllib.request.Request(url, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def backoff(attempt: int, base: float = 30.0, cap: float = 3600.0) -> float:
    return min(cap, base * (2 ** (attempt - 1)))


def run_once(box, secret: str, send=http_post, now: float | None = None, max_attempts: int = 8) -> dict:
    if not secret:
        return {"sent": 0, "skipped": "OUTBOX_SIGNING_SECRET is not set, so nothing is sent unsigned"}
    now = time.time() if now is None else now
    done = {"acknowledged": 0, "retry": 0, "dead": 0}
    for mid, key, target, payload, attempt in box.claim_due(now):
        body = json.dumps(json.loads(payload), sort_keys=True).encode()
        headers = {"Content-Type": "application/json", "Idempotency-Key": key, HEADER: sign(secret, body, int(now))}
        try:
            status, err = send(target, body, headers), None
        except Exception as e:  # network error, timeout: outcome unknown, so retry with the same key
            status, err = None, str(e)
        if status is not None and 200 <= status < 300:
            box.mark(mid, "acknowledged", now, status)
            done["acknowledged"] += 1
        elif status is not None and 400 <= status < 500 and status not in RETRYABLE:
            box.mark(mid, "dead", now, status, f"receiver rejected the claim ({status})")
            done["dead"] += 1
        elif attempt >= max_attempts:
            box.mark(mid, "dead", now, status, err or f"gave up after {attempt} attempts ({status})")
            done["dead"] += 1
        else:
            box.mark(mid, "pending", now, status, err or f"status {status}", next_at=now + backoff(attempt))
            done["retry"] += 1
    return done
