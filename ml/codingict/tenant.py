"""Tenant isolation. Off by default; set MULTI_TENANT=1 to turn it on.

A tenant is the email domain of the signed-in user, taken from the header only the trusted web proxy can send. Each
tenant gets its own workspace folder: its own flows, encounters, audit log and feedback. Trained models are shared
and read-only (a link to the main models folder). Without MULTI_TENANT every request uses the one shared workspace.
"""
from __future__ import annotations

import contextvars
import os
import re
import subprocess
from pathlib import Path

current: contextvars.ContextVar[str | None] = contextvars.ContextVar("tenant", default=None)


def enabled() -> bool:
    return os.environ.get("MULTI_TENANT", "") in ("1", "true", "yes")


def from_email(email: str | None) -> str | None:
    if not email or "@" not in email:
        return None
    slug = re.sub(r"[^a-z0-9]+", "-", email.rsplit("@", 1)[1].lower()).strip("-")
    return slug[:60] or None


def root_for(base: Path, tenant: str) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,59}", tenant):
        raise ValueError("bad tenant id")
    root = base / "tenants" / tenant
    root.mkdir(parents=True, exist_ok=True)
    link = root / "models"
    if not link.exists() and not link.is_symlink():
        target = (base / "models").resolve()
        try:
            link.symlink_to(target, target_is_directory=True)
        except OSError:  # Windows without symlink privilege: a junction needs no elevation
            if os.name == "nt":
                subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)],
                               stdin=subprocess.DEVNULL, capture_output=True, check=False)
    return root
