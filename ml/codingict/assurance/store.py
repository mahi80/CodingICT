"""Append-only, hash-chained assurance log. Each entry holds the SHA-256 of the previous one, so an edit or a deleted
entry anywhere breaks the chain and ``verify`` says where.

By default it is a file in the workspace. With ASSURANCE_DATABASE_URL set, the assurance log itself lives in
PostgreSQL behind database roles that let the application read it and nothing more (see ``pg.py``); the access log
and the alert log are the application's own records and stay files."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

from . import pg

GENESIS = "0" * 64


class TamperedError(RuntimeError):
    pass


def _digest(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


class AssuranceStore:
    def __init__(self, root: Path, folder: str = "assurance", name: str = "log.jsonl"):
        self.root = Path(root)
        self.dir = self.root / folder
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / name
        self._lock = threading.Lock()
        self.pg = (folder, name) == ("assurance", "log.jsonl") and pg.enabled()
        self.tenant = pg.tenant_key(root) if self.pg else None

    def _file_entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(x) for x in self.path.read_text().splitlines() if x.strip()]

    def _all(self) -> list[dict]:
        if self.pg:
            rows = pg.log_entries(self.tenant)
            if rows:
                return rows
            # Nothing in PostgreSQL yet: the file log is carried over on the first write, and is still the record.
        return self._file_entries()

    def entries(self, kind: str | None = None) -> list[dict]:
        return [r for r in self._all() if kind is None or r["kind"] == kind]

    def adopt(self) -> int:
        """In PostgreSQL mode, carry the workspace's file log and controls over once. Needs the writer role."""
        if not self.pg:
            return 0
        controls = self.dir / "controls.json"
        return pg.adopt(self.root, self._file_entries(), controls.read_text() if controls.exists() else None, _digest)

    def _last_hash(self) -> str:
        if not self.path.exists():
            return GENESIS
        last = ""
        with self.path.open() as f:
            for line in f:
                if line.strip():
                    last = line
        return json.loads(last)["hash"] if last else GENESIS

    def append(self, kind: str, body: dict) -> dict:
        if self.pg:
            self.adopt()
            return pg.log_append(self.tenant, kind, body, _digest)
        with self._lock:
            entry = {"kind": kind, "at": time.time(), "prev": self._last_hash(), **body}
            entry["hash"] = _digest(entry)
            with self.path.open("a") as f:
                f.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
            return entry

    def verify(self) -> dict:
        prev, n = GENESIS, 0
        for n, e in enumerate(self.entries(), 1):
            if e.get("prev") != prev or _digest(e) != e.get("hash"):
                raise TamperedError(f"assurance log broken at entry {n}")
            prev = e["hash"]
        return {"ok": True, "entries": n, "head": prev}

    def checked(self) -> set[str]:
        return {e["encounter_id"] for e in self.entries("reverified")}
