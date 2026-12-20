"""Keys for the systems that send documents in, and the record of what they sent.

A hospital's interface engine, an EHR or a TPA's portal cannot sign in as a person. Each gets a key of its own, made
by an admin, that opens the door for sending systems and nothing else: POST /inbound/documents for clinical documents
sent as messages, POST /inbound/files for scans and files. A key is not a user. It cannot read the queue, change a
flow or approve anything. It can ask what became of the messages it sent itself (GET /inbound/messages), and of no
others: not another key's, not a person's. A document it posts goes through the same coding flow, checks and review as a note a
person runs; a file it posts goes through the same checks and is filed in its patient's case as an upload on the
Cases page is.

- The key is shown once, when it is made. Only its SHA-256 is kept, so it cannot be read back from this server, from
  the database or from a backup. The secret part is 192 random bits, so a plain hash is enough.
- A key names the workspace it belongs to (cik_<workspace>_<id>_<secret>), so the door knows whose rows to look in.
  The name is believed only when that workspace holds the key.
- Revoking is immediate: the next message with that key is refused.
- Every message is recorded: which key, when, its size and SHA-256, the format, the sender's own reference (a
  message's control id, a file's name) and what happened. The body is not kept here; a note is kept with its
  encounter and a file with its case, as for any note or upload.
- A system that sends the same bytes twice with the same key (a retry after a time-out) gets the first answer again,
  whichever of the two addresses it used. Nothing is coded or filed twice.
- What was refused is not remembered as an answer: sent again, it is read again. So a file refused at one address
  can be sent to the other, and a document refused before a reader was improved can be sent again afterwards.

PostgreSQL when DATABASE_URL is set (tables integration_keys and inbound_messages, one tenant's rows only), else a
SQLite file in the workspace: local development and tests.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import time
import uuid
from functools import lru_cache
from pathlib import Path

from .db import DB, tenant_of
from .once import built_once

TOKEN = re.compile(r"cik_([a-z0-9][a-z0-9-]{0,59})_([0-9a-f]{12})_([0-9a-f]{48})")
MAX_ACTIVE = 20                  # keys in use per workspace: one per sending system, not one per message
STALE_SECONDS = 600              # a message still marked "received" after this long was cut short; a resend redoes it
DOOR = "/inbound/documents"      # clinical documents sent as messages: HL7 v2, FHIR R4, C-CDA
FILE_DOOR = "/inbound/files"     # scans and files: PDF, images, Word, text
RESULTS = "/inbound/messages"    # what became of the messages a key sent: that key reads its own, nothing else
KEY_CHECK = "/inbound/key"       # is this key known: asked by the web service before it reads a body
MESSAGE_ID = re.compile(r"in-[0-9a-f]{16}")
_NO_KEY = "0" * 64

KEY_COLUMNS = "id, name, created, created_by, revoked, revoked_by, last_used, uses"
MESSAGE_COLUMNS = ("id, key_id, source, received, sha256, bytes, format, document_type, source_ref, status, reason, "
                   "encounter_id, encounter_status")


def parse(token: str | None) -> tuple[str, str, str] | None:
    """(workspace, key id, secret) from a key as it was shown, or None when it is not shaped like one."""
    m = TOKEN.fullmatch((token or "").strip())
    return (m.group(1), m.group(2), m.group(3)) if m else None


def _name(name: str | None) -> str:
    n = " ".join((name or "").split())
    if not 3 <= len(n) <= 60 or any(ord(c) < 32 or ord(c) == 127 for c in n):
        raise ValueError("give the sending system a name of 3 to 60 characters, for example 'Sunrise HIS (Mirth)'")
    return n


class Integrations:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.tenant = tenant_of(self.root)
        self.db = DB(self.root / "integrations.sqlite", tenant=self.tenant)
        self.db.store_table("integration_keys", """id TEXT NOT NULL, name TEXT NOT NULL, secret_hash TEXT NOT NULL,
            created REAL NOT NULL, created_by TEXT, revoked REAL, revoked_by TEXT, last_used REAL,
            uses INTEGER NOT NULL DEFAULT 0""", key="id")
        self.db.store_table("inbound_messages", """id TEXT NOT NULL, key_id TEXT NOT NULL, source TEXT NOT NULL,
            received REAL NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL, format TEXT, document_type TEXT,
            source_ref TEXT, status TEXT NOT NULL, reason TEXT, encounter_id TEXT, encounter_status TEXT,
            reply TEXT""", key="id", unique=("key_id, sha256",))

    # ------------------------------------------------------------------ keys
    @staticmethod
    def _key(r) -> dict:
        d = dict(zip(KEY_COLUMNS.split(", "), r))
        return {**d, "uses": int(d["uses"] or 0), "active": d["revoked"] is None}

    def keys(self) -> list[dict]:
        rows = self.db.execute(f"SELECT {KEY_COLUMNS} FROM integration_keys ORDER BY created DESC").fetchall()
        return [self._key(r) for r in rows]

    def create(self, name: str | None, actor: str | None, now: float | None = None) -> dict:
        """Make a key for one sending system. The returned "key" is the only time the key itself exists outside the
        system it is given to."""
        n = _name(name)
        now = time.time() if now is None else now
        kid, secret = secrets.token_hex(6), secrets.token_hex(24)
        with self.db.transaction() as tx:
            tx.lock("integration_keys")
            active = tx.execute("SELECT name FROM integration_keys WHERE revoked IS NULL").fetchall()
            if any(a[0].lower() == n.lower() for a in active):
                raise ValueError(f"a key named {n!r} is already in use; revoke it first or pick another name")
            if len(active) >= MAX_ACTIVE:
                raise ValueError(f"this workspace already has {MAX_ACTIVE} keys in use; revoke one that is no longer needed")
            tx.execute("INSERT INTO integration_keys (id, name, secret_hash, created, created_by) VALUES (?,?,?,?,?)",
                       (kid, n, hashlib.sha256(secret.encode()).hexdigest(), now, actor))
        made = next(k for k in self.keys() if k["id"] == kid)
        return {**made, "key": f"cik_{self.tenant}_{kid}_{secret}"}

    def revoke(self, kid: str, actor: str | None, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        done = self.db.execute("UPDATE integration_keys SET revoked=?, revoked_by=? WHERE id=? AND revoked IS NULL",
                               (now, actor, kid)).rowcount
        found = [k for k in self.keys() if k["id"] == kid]
        if not found:
            raise KeyError(kid)
        if not done:
            raise ValueError("this key was already revoked")
        return found[0]

    def check(self, kid: str, secret: str) -> dict | None:
        """The key's id and name when the secret is right and the key is in use, else None. The comparison takes the
        same time whether or not the id exists."""
        r = self.db.execute("SELECT id, name, secret_hash, revoked FROM integration_keys WHERE id=?", (kid,)).fetchone()
        same = hmac.compare_digest(hashlib.sha256(secret.encode()).hexdigest(), r[2] if r else _NO_KEY)
        if not r or not same or r[3] is not None:
            return None
        return {"id": r[0], "name": r[1]}

    # ------------------------------------------------------------------ messages
    @staticmethod
    def _message(r) -> dict:
        return dict(zip(MESSAGE_COLUMNS.split(", "), r))

    def begin(self, key: dict, body: bytes, now: float | None = None) -> tuple[dict, bool]:
        """Record that a message arrived. Returns (its row, mine). `mine` is False when the same bytes came with the
        same key before and that message was accepted or is still being worked on: the caller then repeats the stored
        reply (row["reply"]) or asks the sender to wait. A message that failed, was refused, or was cut short more
        than STALE_SECONDS ago, is handed to this caller to do again, under the same id."""
        now = time.time() if now is None else now
        digest = hashlib.sha256(body).hexdigest()
        mid = f"in-{uuid.uuid4().hex[:16]}"
        # The unique (key, sha256) decides, not a check made beforehand: two copies arriving at once cannot both insert.
        mine = first = self.db.execute(
            "INSERT INTO inbound_messages (id, key_id, source, received, sha256, bytes, status) VALUES (?,?,?,?,?,?,'received') "
            "ON CONFLICT DO NOTHING", (mid, key["id"], key["name"], now, digest, len(body))).rowcount == 1
        if not mine:
            mid = self.db.execute("SELECT id FROM inbound_messages WHERE key_id=? AND sha256=?", (key["id"], digest)).fetchone()[0]
            # The old reply goes with the old outcome, so that a copy arriving meanwhile is asked to wait and is not
            # handed an answer that is being replaced.
            mine = self.db.execute(
                "UPDATE inbound_messages SET received=?, status='received', reason=NULL, reply=NULL WHERE id=? AND "
                "(status IN ('failed', 'rejected') OR (status='received' AND received<?))",
                (now, mid, now - STALE_SECONDS)).rowcount == 1
        # `uses` counts messages, so a repeat of one already counted only moves the time the key was last used.
        self.db.execute(f"UPDATE integration_keys SET last_used=?, uses=uses+{1 if first else 0} WHERE id=?", (now, key["id"]))
        r = self.db.execute(f"SELECT {MESSAGE_COLUMNS}, reply FROM inbound_messages WHERE id=?", (mid,)).fetchone()
        return {**self._message(r[:-1]), "reply": json.loads(r[-1]) if r[-1] else None}, mine

    def finish(self, mid: str, status: str, reply: dict | None = None, reason: str | None = None) -> None:
        """What happened to a message. `reply` is what the sender was told, kept so that a resend is told the same."""
        enc = (reply or {}).get("encounter") or {}
        self.db.execute(
            "UPDATE inbound_messages SET status=?, reason=?, format=?, document_type=?, source_ref=?, encounter_id=?, "
            "encounter_status=?, reply=? WHERE id=?",
            (status, (reason or (reply or {}).get("reason") or "")[:300] or None, (reply or {}).get("format"),
             ((reply or {}).get("document_type") or "")[:80] or None, ((reply or {}).get("source_ref") or "")[:80] or None,
             enc.get("encounter_id"), enc.get("status"), json.dumps(reply) if reply is not None else None, mid))

    def received(self, limit: int = 50) -> list[dict]:
        """The latest messages, newest first. `cases` lists the cases a file was filed in (from the reply the sender
        was given); the rest of that reply stays where it is."""
        rows = self.db.execute(f"SELECT {MESSAGE_COLUMNS}, reply FROM inbound_messages ORDER BY received DESC LIMIT ?",
                               (min(max(int(limit), 1), 200),)).fetchall()
        out = []
        for r in rows:
            filed = (json.loads(r[-1]) if r[-1] else {}).get("cases") or []
            out.append({**self._message(r[:-1]), "cases": [c["case_id"] for c in filed if c.get("case_id")]})
        return out

    def sent_by(self, key_id: str, limit: int = 50, before: float | None = None) -> list[dict]:
        """The messages one key sent, newest first; `before` (a `received` time) pages back. No other key's rows."""
        rows = self.db.execute(
            f"SELECT {MESSAGE_COLUMNS} FROM inbound_messages WHERE key_id=? AND received<? ORDER BY received DESC LIMIT ?",
            (key_id, float(before) if before is not None else 1e18, min(max(int(limit), 1), 100))).fetchall()
        return [self._message(r) for r in rows]

    def sent_one(self, key_id: str, mid: str) -> dict | None:
        """One message with the reply its sender was given, when this key sent it; None otherwise, whatever the reason."""
        r = self.db.execute(f"SELECT {MESSAGE_COLUMNS}, reply FROM inbound_messages WHERE id=? AND key_id=?",
                            (mid, key_id)).fetchone()
        return {**self._message(r[:-1]), "reply": json.loads(r[-1]) if r[-1] else None} if r else None

    def summary(self, now: float | None = None) -> dict:
        """For the Connections page: keys in use, and what has come through the door."""
        now = time.time() if now is None else now
        active = self.db.execute("SELECT COUNT(*) FROM integration_keys WHERE revoked IS NULL").fetchone()[0]
        total, last = self.db.execute("SELECT COUNT(*), MAX(received) FROM inbound_messages").fetchone()
        day = self.db.execute("SELECT COUNT(*) FROM inbound_messages WHERE received>=?", (now - 86400,)).fetchone()[0]
        return {"keys_in_use": int(active), "messages_total": int(total), "messages_last_day": int(day), "last_received": last}


@built_once
@lru_cache(maxsize=64)
def store_for(root: str) -> Integrations:
    """The one store of a workspace folder in this process: the door, the key pages and the Connections page share it."""
    return Integrations(Path(root))

