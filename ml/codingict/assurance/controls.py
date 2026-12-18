"""What assurance has switched off. The router reads this file before it auto-codes; only assurance writes it, and
only a person (through the API, with a reason) turns automation back on."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from ..router import code_family


def tenant_limit() -> int:
    """Demoted families in a workspace at which assurance stops all auto-coding there."""
    return max(1, int(os.environ.get("CODINGICT_ASSURANCE_TENANT_LIMIT", "3")))


class Controls:
    def __init__(self, root: Path):
        self.path = Path(root) / "assurance" / "controls.json"

    def load(self) -> dict:
        if not self.path.exists():
            return {"families": {}, "all": None}
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {"families": {}, "all": {"reason": "assurance controls unreadable: failing closed", "at": 0}}

    def _save(self, c: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(c, indent=2, sort_keys=True))
        os.replace(tmp, self.path)

    def demote(self, family: str, reason: str, evidence: dict) -> dict:
        c = self.load()
        c["families"][family] = {"reason": reason, "at": time.time(), "evidence": evidence}
        if c.get("all") is None and len(c["families"]) >= tenant_limit():
            c["all"] = {"reason": f"{len(c['families'])} code families demoted by assurance", "at": time.time()}
        self._save(c)
        return c

    def restore(self, family: str | None) -> dict:
        c = self.load()
        if family is None:
            c["all"] = None
        else:
            c["families"].pop(family, None)
        self._save(c)
        return c


def forced_review(root: Path | None, codes: list[str]) -> str | None:
    """The reason assurance blocks auto-coding these codes in this workspace, or None."""
    if root is None:
        return None
    c = Controls(root).load()
    if c.get("all"):
        return f"Intelligence Assurance paused auto-coding here: {c['all']['reason']}"
    hit = sorted({code_family(x) for x in codes} & set(c.get("families") or {}))
    if hit:
        return "Intelligence Assurance paused auto-coding for " + ", ".join(
            f"{f} ({c['families'][f]['reason']})" for f in hit)
    return None
