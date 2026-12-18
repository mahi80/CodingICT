"""Durable outbox table: PostgreSQL when DATABASE_URL is set, else a SQLite file in the workspace.

States: pending -> sending -> acknowledged | pending (retry) | dead.
A message may only be created for a claim that a person approved, or that the rules and router passed with no flag.
A model score on its own never creates a message.
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from pathlib import Path

from ..db import DB, tenant_of

APPROVALS = {"human", "rules_and_router"}


class NotApproved(ValueError):
    pass


def claim_key(claim: dict) -> str:
    core = {"encounter_id": claim.get("encounter_id"), "icd10": claim.get("icd10"), "em": claim.get("em")}
    return hashlib.sha256(json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()[:32]


COLUMNS = ("id", "key", "target", "payload", "approval", "state", "attempts", "next_at", "lease_until", "last_status",
           "last_error", "created", "updated")


class Outbox:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # PostgreSQL when DATABASE_URL is set (the workspace's old outbox.sqlite is carried over once), else the file.
        self.db = DB(self.path, tenant=tenant_of(self.path.parent))
        self.t = "billing_outbox" if self.db.kind == "postgres" else "outbox"
        self.db.store_table(self.t, """id TEXT NOT NULL, key TEXT NOT NULL, target TEXT NOT NULL, payload TEXT NOT NULL,
            approval TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL,
            lease_until REAL, last_status INTEGER, last_error TEXT, created REAL NOT NULL, updated REAL NOT NULL""",
                            key="id", unique=("key, target",))
        self.db.adopt_sqlite(self.path, "outbox", {self.t: ("outbox", COLUMNS)})

    def enqueue(self, claim: dict, target: str, approval: str, now: float | None = None) -> dict:
        """Write one message. Same claim + same target twice returns the existing row (no duplicate)."""
        if approval not in APPROVALS:
            raise NotApproved("a claim may only be sent after a person approved it, or the rules and router passed it")
        if not claim or not claim.get("icd10"):
            raise NotApproved("only a finalized claim with at least one diagnosis can be sent")
        if not target.startswith("https://") and not target.startswith("http://localhost"):
            raise ValueError("the billing endpoint must use https")
        now = time.time() if now is None else now
        key = claim_key(claim)
        mid = f"msg-{uuid.uuid4().hex[:16]}"
        # The unique (key, target) decides, not a check made beforehand: two requests at once cannot both insert.
        added = self.db.execute(
            f"INSERT INTO {self.t} (id,key,target,payload,approval,state,next_at,created,updated) "
            "VALUES (?,?,?,?,?,'pending',?,?,?) ON CONFLICT DO NOTHING",
            (mid, key, target, json.dumps(claim, default=str), approval, now, now, now)).rowcount == 1
        if not added:
            mid = self.db.execute(f"SELECT id FROM {self.t} WHERE key=? AND target=?", (key, target)).fetchone()[0]
        return {**self.get(mid), "duplicate": not added}

    def get(self, mid: str) -> dict | None:
        r = self.db.execute("SELECT id,key,target,approval,state,attempts,next_at,last_status,last_error,created,updated,payload "
                            f"FROM {self.t} WHERE id=?", (mid,)).fetchone()
        if not r:
            return None
        p = json.loads(r[11])
        return {"id": r[0], "key": r[1], "target": r[2], "approval": r[3], "state": r[4], "attempts": r[5], "next_at": r[6],
                "last_status": r[7], "last_error": r[8], "created": r[9], "updated": r[10], "encounter_id": p.get("encounter_id")}

    def list(self, state: str | None = None, limit: int = 100) -> list[dict]:
        q = f"SELECT id FROM {self.t}" + (" WHERE state=?" if state else "") + " ORDER BY created DESC LIMIT ?"
        return [self.get(r[0]) for r in self.db.execute(q, ((state, limit) if state else (limit,))).fetchall()]

    def claim_due(self, now: float, lease: float = 60.0, limit: int = 20) -> list[tuple[str, str, str, str, int]]:
        """Take due messages for sending. A 'sending' row whose lease ran out (worker crashed) is taken again.
        One transaction: on PostgreSQL the rows are locked as they are read, and a row another worker is taking at
        this moment is skipped, so no message is handed to two workers."""
        lock = " FOR UPDATE SKIP LOCKED" if self.db.kind == "postgres" else ""
        with self.db.transaction() as tx:
            rows = tx.execute(
                f"SELECT id,key,target,payload,attempts FROM {self.t} WHERE (state='pending' AND next_at<=?) "
                f"OR (state='sending' AND lease_until<?) ORDER BY next_at LIMIT ?{lock}", (now, now, limit)).fetchall()
            for r in rows:
                tx.execute(f"UPDATE {self.t} SET state='sending', lease_until=?, attempts=attempts+1, updated=? WHERE id=?",
                           (now + lease, now, r[0]))
        return [(r[0], r[1], r[2], r[3], r[4] + 1) for r in rows]

    def mark(self, mid: str, state: str, now: float, status: int | None = None, error: str | None = None,
             next_at: float | None = None) -> None:
        self.db.execute(f"UPDATE {self.t} SET state=?, last_status=?, last_error=?, next_at=COALESCE(?, next_at), "
                        "lease_until=NULL, updated=? WHERE id=?", (state, status, (error or "")[:300] or None, next_at, now, mid))

    def requeue(self, mid: str, now: float | None = None) -> dict:
        """A person sends a dead message again (after fixing the receiver)."""
        now = time.time() if now is None else now
        n = self.db.execute(f"UPDATE {self.t} SET state='pending', attempts=0, next_at=?, updated=? WHERE id=? AND state='dead'",
                            (now, now, mid)).rowcount
        if not n:
            raise ValueError("only a dead message can be sent again")
        return self.get(mid)

    def counts(self) -> dict:
        return dict(self.db.execute(f"SELECT state, COUNT(*) FROM {self.t} GROUP BY state").fetchall())
