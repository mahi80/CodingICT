"""Clearinghouse adapters. `send(text)` hands over an 837 and returns any responses that come back at once.

- SandboxAdapter: the labelled simulator in sandbox.py; answers immediately with 999, 277CA and 835.
- None configured: submissions wait in the outbox (visible) until a real adapter is set up.

A real adapter (Availity, Change/Optum, Stedi, Waystar, or SFTP) is added here once the owner has a sandbox account and
its implementation guide; credentials come from environment settings, never from the repository.
"""
from __future__ import annotations

import os

from . import sandbox
from .x12 import segments


class SandboxAdapter:
    name = "sandbox"

    def __init__(self, claims):
        self.claims = claims

    def send(self, text: str) -> list[str]:
        pcn = next((s[1] for s in segments(text) if s[0] == "CLM"), None)
        c = self.claims.by_pcn(pcn) if pcn else None
        scenario = (c or {}).get("sandbox_scenario") or "paid"
        control = int(next(s[13] for s in segments(text) if s[0] == "ISA"))
        out = sandbox.respond(text, scenario, 900000 + control * 3, f"SBX{control:08d}")
        return [out[k] for k in ("999", "277CA", "835") if k in out]


def configured(claims):
    """The adapter named by RCM_CLEARINGHOUSE (only 'sandbox' exists today); None when unset."""
    name = (os.environ.get("RCM_CLEARINGHOUSE") or "sandbox").lower()
    if name == "sandbox":
        return SandboxAdapter(claims)
    return None
