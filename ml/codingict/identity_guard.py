"""Keep development-only identity shortcuts out of production.

Locally the API may run without BACKEND_TOKEN (no sign-in, any origin) and the web app with AUTH_DISABLED=1. Those
shortcuts must never reach a deployed service, so production refuses to start without a backend token. Production
means CODINGICT_ENV=production, or running on Render (Render sets RENDER on every service). The token is compared in
constant time, and a second token (BACKEND_TOKEN_NEXT) is accepted while the shared secret is being rotated.
"""
from __future__ import annotations

import hmac
import os


class InsecureConfiguration(RuntimeError):
    pass


def is_production(env: dict | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get("CODINGICT_ENV", "").lower() == "production" or env.get("RENDER", "").lower() in ("true", "1", "yes")


def check_startup(env: dict | None = None) -> None:
    """Raise if this process would serve production without the shared backend token."""
    env = os.environ if env is None else env
    if is_production(env) and not env.get("BACKEND_TOKEN"):
        raise InsecureConfiguration("BACKEND_TOKEN must be set in production: without it the API has no sign-in")
    if is_production(env) and env.get("AUTH_DISABLED") == "1":
        raise InsecureConfiguration("AUTH_DISABLED=1 is for local development only and cannot be used in production")


def tokens(env: dict | None = None) -> list[str]:
    """[current, next]: the token in use and the one being rotated in (empty strings when unset)."""
    env = os.environ if env is None else env
    return [env.get("BACKEND_TOKEN", ""), env.get("BACKEND_TOKEN_NEXT", "")]


def token_ok(given: str | None, accepted: list[str]) -> bool:
    """Constant-time check of the token the web proxy sent against every accepted token."""
    g = (given or "").encode()
    ok = False
    for t in accepted:
        if t:
            ok |= hmac.compare_digest(g, t.encode())  # no early exit: timing does not reveal which token matched
    return ok
