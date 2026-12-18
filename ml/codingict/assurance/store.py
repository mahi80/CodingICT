"""Append-only, hash-chained assurance log. Each line holds the SHA-256 of the previous line, so an edit or a deleted
line anywhere breaks the chain and ``verify`` says where."""
from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

GENESIS = "0" * 64


class TamperedError(RuntimeError):
    pass


def _digest(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


class AssuranceStore:
    def __init__(self, root: Path, folder: str = "assurance", name: str = "log.jsonl"):
        self.dir = Path(root) / folder
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / name
        self._lock = threading.Lock()

    def entries(self, kind: str | None = None) -> list[dict]:
        if not self.path.exists():
            return []
        rows = [json.loads(x) for x in self.path.read_text().splitlines() if x.strip()]
        return [r for r in rows if kind is None or r["kind"] == kind]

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
