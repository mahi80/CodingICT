"""Append-only, hash-chained assurance log. Each entry holds the SHA-256 of the previous one, so an edit or a deleted
entry anywhere breaks the chain and ``verify`` says where.

By default it is a file in the workspace. With ASSURANCE_DATABASE_URL set, the assurance log itself lives in
PostgreSQL behind database roles that let the application read it and nothing more (see ``pg.py``); the access log
and the alert log are the application's own records and stay files.

A file log has one lock for the whole process, whichever store object writes: the callers make a new object for
every write, so a lock kept on the object guarded nothing, and two threads writing at the same moment both chained
onto the same last entry. That broke the chain with nobody having altered anything. The alert log has several
writers (the workers and the request threads). The lock holds within one process, which is how the API runs."""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

from . import pg

GENESIS = "0" * 64
BLOCK = 4096                     # how much of the end of a log is read at first to find its last entry
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


class TamperedError(RuntimeError):
    pass


def _digest(entry: dict) -> str:
    body = {k: v for k, v in entry.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def _lock_for(path: Path) -> threading.Lock:
    """The one lock of a log file in this process, however the path to it is spelled."""
    key = os.path.realpath(path)
    with _LOCKS_GUARD:
        if key not in _LOCKS:
            _LOCKS[key] = threading.Lock()
        return _LOCKS[key]


def _last_line(f) -> str:
    """The last line that is not blank of a file opened in binary mode, found from its end: one block is read, and
    more only while the line reaches further back. '' when the file has no such line. Every write used to read the
    whole log for this, and the access log gets a line for every read of patient data."""
    end = f.seek(0, os.SEEK_END)
    tail, size = b"", BLOCK
    while end > 0:
        start = max(0, end - size)
        f.seek(start)
        block = b""
        while len(block) < end - start:           # a read may return less than it was asked for
            more = f.read(end - start - len(block))
            if not more:
                break
            block += more
        tail, end = block + tail, start
        text = tail.rstrip()
        cut = text.rfind(b"\n")
        if cut != -1 or start == 0:
            return text[cut + 1:].decode()
        size *= 2
    return ""


class AssuranceStore:
    def __init__(self, root: Path, folder: str = "assurance", name: str = "log.jsonl"):
        self.root = Path(root)
        self.dir = self.root / folder
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / name
        self._lock = _lock_for(self.path)
        self.pg = (folder, name) == ("assurance", "log.jsonl") and pg.enabled()
        self.tenant = pg.tenant_key(root) if self.pg else None

    def _file_entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        with self._lock:                          # never a line that a writer is in the middle of
            text = self.path.read_text()
        return [json.loads(x) for x in text.splitlines() if x.strip()]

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
        with self.path.open("rb") as f:
            last = _last_line(f)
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
