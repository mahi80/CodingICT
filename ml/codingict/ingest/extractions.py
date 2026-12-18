"""Versioned extractions and recorded corrections for uploaded documents (handoff item 70).

Every upload's reading (OCR text, document class, structured record, quality, cross-check, route) is stored as
version 1 and never changed. A person who fixes a reading creates the next version: each change names the field, the
value before and after, the reason, the reviewer and the time, and is refused if the value before is not what the
current version says (someone else changed it first). Reading a document always gives the latest version and its
history.

Retention and deletion: content (text, record, cross-check text) can be erased for one document on request, or swept
once it is older than the retention period (CODINGICT_EXTRACTION_RETENTION_DAYS, unset = keep). Erasing keeps a
tombstone: hashes, versions, who corrected what field and who erased it and why, but no clinical content. The stored
original file is removed with it. Rows carry their tenant and every query filters on it; on PostgreSQL the database
enforces the same (row-level security on the tenant column, with the store's tenant named on every connection).
"""
from __future__ import annotations

import copy
import json
import os
import re
import time
import uuid
from pathlib import Path

from ..db import DB


class ExtractionError(ValueError):
    pass


_PATH = re.compile(r"^(text|record(\.[A-Za-z0-9_]+|\[\d+\])+)$")


def _get(obj, path: str):
    cur = obj
    for part in re.findall(r"\.?([A-Za-z0-9_]+)|\[(\d+)\]", path):
        key, idx = part
        cur = cur[int(idx)] if idx else cur[key]
    return cur


def _set(obj, path: str, value) -> None:
    parts = re.findall(r"\.?([A-Za-z0-9_]+)|\[(\d+)\]", path)
    cur = obj
    for key, idx in parts[:-1]:
        cur = cur[int(idx)] if idx else cur[key]
    key, idx = parts[-1]
    if idx:
        cur[int(idx)] = value
    else:
        if key not in cur:
            raise ExtractionError(f"{path} is not a field of this record")
        cur[key] = value


class ExtractionStore:
    def __init__(self, path: Path, tenant: str, db_url: str | None = None, db_schema: str | None = None):
        self.tenant = tenant
        self.db = DB(path, db_url, db_schema, tenant=tenant)      # every connection names this store's tenant
        self.db.setup_once("extractions", self._tables)

    def _tables(self) -> None:
        pg = self.db.kind == "postgres"
        self.db.execute("create table if not exists extractions (tenant text not null, sha256 text not null,"
                        " version integer not null, id text not null, created double precision not null,"
                        " actor text not null, body text, erased double precision, primary key (tenant, sha256, version))")
        self.db.execute(("create table if not exists extraction_events (id bigserial primary key," if pg else
                         "create table if not exists extraction_events (id integer primary key autoincrement,") +
                        " tenant text not null, sha256 text not null, at double precision not null, actor text not null,"
                        " kind text not null, body text)")
        self.db.enable_rls(["extractions", "extraction_events"], column="tenant")

    def _event(self, sha: str, actor: str, kind: str, **body) -> None:
        self.db.execute("insert into extraction_events (tenant, sha256, at, actor, kind, body) values (?, ?, ?, ?, ?, ?)",
                        (self.tenant, sha, time.time(), actor, kind, json.dumps(body, default=str)))

    def _latest(self, sha: str) -> tuple[int, dict | None, float | None] | None:
        r = self.db.execute("select version, body, erased from extractions where tenant = ? and sha256 = ?"
                            " order by version desc limit 1", (self.tenant, sha)).fetchone()
        return None if r is None else (r[0], json.loads(r[1]) if r[1] else None, r[2])

    def erased(self, sha: str) -> float | None:
        """When this document's content was erased from this workspace; None when it is held, or was never seen.
        An erased document is not taken in again (ingest_api.refuse_erased): its tombstone would stay "erased" while
        a fresh copy of the original sat on disk, out of reach of the retention sweep."""
        latest = self._latest(sha)
        return latest[2] if latest else None

    def record(self, out: dict, filename: str, actor: str) -> dict:
        """Version 1 of a document's reading. A re-upload of the same bytes keeps the existing versions."""
        sha = out["file"]["sha256"]
        if self._latest(sha):
            return self.summary(sha)
        body = {"filename": filename, "engine": out["layout"]["engine"], "text": out["text"], "class": out["class"],
                "record": out["record"], "quality": out["layout"].get("quality"), "route": out["route"],
                "reasons": out["reasons"], "cross_check": out.get("cross_check"), "corrections": []}
        self.db.execute("insert into extractions (tenant, sha256, version, id, created, actor, body) values (?, ?, 1, ?, ?, ?, ?)",
                        (self.tenant, sha, f"ext-{uuid.uuid4().hex[:12]}", time.time(), actor, json.dumps(body, default=str)))
        self._event(sha, actor, "extracted", engine=body["engine"], route=body["route"])
        return self.summary(sha)

    def correct(self, sha: str, actor: str, changes: list[dict], reason: str) -> dict:
        """Create the next version with the changes applied. Each change: {field, before, after}."""
        if not changes:
            raise ExtractionError("no changes given")
        if not (reason or "").strip():
            raise ExtractionError("say why the reading is being corrected")
        latest = self._latest(sha)
        if not latest:
            raise LookupError(sha)
        version, body, erased = latest
        if erased or body is None:
            raise ExtractionError("this document's content was erased; it cannot be corrected")
        new = copy.deepcopy(body)
        applied = []
        for ch in changes:
            field, before, after = ch.get("field", ""), ch.get("before"), ch.get("after")
            if not _PATH.match(field or ""):
                raise ExtractionError(f"{field!r}: use 'text' or a record path such as record.total or record.lines[2].amount")
            if field == "text":
                if not isinstance(before, str) or not before or new["text"].count(before) != 1:
                    raise ExtractionError("for 'text', 'before' must be a passage that appears exactly once")
                new["text"] = new["text"].replace(before, str(after))
            else:
                try:
                    current = _get(new, field)
                except (KeyError, IndexError, TypeError):
                    raise ExtractionError(f"{field} is not a field of this record")
                if current != before:
                    raise ExtractionError(f"{field} is now {current!r}, not {before!r}; reload and try again")
                _set(new, field, after)
            applied.append({"field": field, "before": before, "after": after})
        entry = {"version": version + 1, "by": actor, "at": time.time(), "reason": reason.strip()[:500], "changes": applied}
        new["corrections"] = list(body.get("corrections") or []) + [entry]
        new["route_before_correction"] = body.get("route")
        self.db.execute("insert into extractions (tenant, sha256, version, id, created, actor, body) values (?, ?, ?, ?, ?, ?, ?)",
                        (self.tenant, sha, version + 1, f"ext-{uuid.uuid4().hex[:12]}", time.time(), actor,
                         json.dumps(new, default=str)))
        self._event(sha, actor, "corrected", version=version + 1, fields=[c["field"] for c in applied])
        return self.summary(sha)

    def summary(self, sha: str) -> dict:
        rows = self.db.execute("select version, id, created, actor, body, erased from extractions where tenant = ? and"
                               " sha256 = ? order by version", (self.tenant, sha)).fetchall()
        if not rows:
            raise LookupError(sha)
        latest = rows[-1]
        body = json.loads(latest[4]) if latest[4] else None
        ev = self.db.execute("select at, actor, kind, body from extraction_events where tenant = ? and sha256 = ? order by id",
                             (self.tenant, sha)).fetchall()
        return {"sha256": sha, "version": latest[0], "id": latest[1], "erased": latest[5], "current": body,
                "versions": [{"version": r[0], "id": r[1], "created": r[2], "actor": r[3], "erased": r[5]} for r in rows],
                "events": [{"at": a, "actor": b, "kind": c, **json.loads(d or "{}")} for a, b, c, d in ev]}

    def version(self, sha: str, version: int) -> dict:
        r = self.db.execute("select body, erased from extractions where tenant = ? and sha256 = ? and version = ?",
                            (self.tenant, sha, int(version))).fetchone()
        if not r:
            raise LookupError(f"{sha} v{version}")
        return {"version": int(version), "erased": r[1], "body": json.loads(r[0]) if r[0] else None}

    def corrections(self, limit: int = 500) -> list[dict]:
        """Every recorded correction (field, before, after, reviewer), newest first: material for OCR evaluation."""
        rows = self.db.execute("select sha256, body from extractions where tenant = ? and version > 1 and body is not null"
                               " order by created desc limit ?", (self.tenant, int(limit))).fetchall()
        out = []
        for sha, b in rows:
            last = (json.loads(b).get("corrections") or [])[-1:]
            for c in last:
                out += [{"sha256": sha, "version": c["version"], "by": c["by"], "at": c["at"], "reason": c["reason"], **ch}
                        for ch in c["changes"]]
        return out

    def erase(self, sha: str, actor: str, reason: str, store_root: Path | None = None) -> dict:
        """Erase this document's content in every version, and its stored original. Keeps a tombstone."""
        if not (reason or "").strip():
            raise ExtractionError("a reason is required to erase a document")
        if not self._latest(sha):
            raise LookupError(sha)
        rows = self.db.execute("select version, body from extractions where tenant = ? and sha256 = ?",
                               (self.tenant, sha)).fetchall()
        now = time.time()
        for v, b in rows:
            body = json.loads(b) if b else {}
            tomb = {"filename": body.get("filename"), "engine": body.get("engine"),
                    "corrections": [{"version": c["version"], "by": c["by"], "at": c["at"],
                                     "fields": [x["field"] for x in c["changes"]]} for c in body.get("corrections") or []]}
            self.db.execute("update extractions set body = ?, erased = ? where tenant = ? and sha256 = ? and version = ?",
                            (json.dumps(tomb), now, self.tenant, sha, v))
        removed = False
        if store_root is not None:
            p = Path(store_root) / "originals" / sha[:2] / sha
            if p.exists():
                p.chmod(0o600)
                p.unlink()
                removed = True
        self._event(sha, actor, "erased", reason=reason.strip()[:500], original_removed=removed)
        return self.summary(sha)

    def sweep(self, actor: str, store_root: Path | None = None, days: float | None = None, now: float | None = None) -> dict:
        """Erase content older than the retention period. Unset retention keeps everything."""
        if days is None:
            raw = os.environ.get("CODINGICT_EXTRACTION_RETENTION_DAYS", "").strip()
            if not raw:
                return {"erased": [], "retention_days": None, "note": "no retention period set; nothing erased"}
            days = float(raw)
        cutoff = (now or time.time()) - days * 86400
        rows = self.db.execute("select sha256, min(created) from extractions where tenant = ? and erased is null"
                               " group by sha256", (self.tenant,)).fetchall()
        gone = [sha for sha, first in rows if first < cutoff]
        for sha in gone:
            self.erase(sha, actor, f"retention: older than {days:g} days", store_root)
        return {"erased": gone, "retention_days": days}
