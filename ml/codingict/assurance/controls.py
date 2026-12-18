"""What assurance has switched off. The coding path reads this before it finalizes a claim on its own; only assurance
writes it, and only a person (through the API, with a reason) turns automation back on.

A file in the workspace by default. With ASSURANCE_DATABASE_URL set it is a PostgreSQL row the application's role can
read and cannot change (``pg.py``). Anything that stops it being read pauses all auto-coding: it fails closed."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from ..router import code_family
from . import pg

UNREADABLE = {"families": {}, "all": {"reason": "assurance controls unreadable: failing closed", "at": 0}}


def tenant_limit() -> int:
    """Demoted families in a workspace at which assurance stops all auto-coding there."""
    return max(1, int(os.environ.get("CODINGICT_ASSURANCE_TENANT_LIMIT", "3")))


class Controls:
    def __init__(self, root: Path):
        self.path = Path(root) / "assurance" / "controls.json"
        self.pg = pg.enabled()
        self.tenant = pg.tenant_key(root) if self.pg else None

    def load(self) -> dict:
        if self.pg:
            try:
                body = pg.controls_load(self.tenant)
                if body is not None:
                    return json.loads(body)
            except Exception:  # noqa: BLE001 - unreachable store, missing grant or bad JSON: stop auto-coding
                return json.loads(json.dumps(UNREADABLE))
            # No row yet: the file controls are carried over on the first write, and still apply until then.
        if not self.path.exists():
            return {"families": {}, "all": None}
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return json.loads(json.dumps(UNREADABLE))

    def _save(self, c: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(c, indent=2, sort_keys=True))
        os.replace(tmp, self.path)

    def _file_start(self) -> str:
        """What the PostgreSQL row starts from the first time: the workspace's file controls, if it has any."""
        if not self.path.exists():
            return json.dumps({"families": {}, "all": None})
        try:
            return json.dumps(json.loads(self.path.read_text()), sort_keys=True)
        except (OSError, ValueError):
            return json.dumps(UNREADABLE)

    def _change(self, fn) -> dict:
        """Apply fn to the controls and save them. In PostgreSQL this is one transaction on the writer's connection,
        so a demotion and a restore cannot overwrite each other, and a failed read never gets saved as a pause."""
        if self.pg:
            out = pg.controls_update(self.tenant, lambda body: json.dumps(fn(json.loads(body)), sort_keys=True),
                                     self._file_start())
            return json.loads(out)
        c = fn(self.load())
        self._save(c)
        return c

    def demote(self, family: str, reason: str, evidence: dict) -> dict:
        def fn(c: dict) -> dict:
            c["families"][family] = {"reason": reason, "at": time.time(), "evidence": evidence}
            if c.get("all") is None and len(c["families"]) >= tenant_limit():
                c["all"] = {"reason": f"{len(c['families'])} code families demoted by assurance", "at": time.time()}
            return c
        return self._change(fn)

    def restore(self, family: str | None) -> dict:
        def fn(c: dict) -> dict:
            if family is None:
                c["all"] = None
            else:
                c["families"].pop(family, None)
            return c
        return self._change(fn)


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
