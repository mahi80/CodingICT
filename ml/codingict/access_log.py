"""Who saw which patient's data (HIPAA 164.312(b) audit controls; SOC 2 CC7.2).

Every successful request that returns note text, an extraction, a case, or a claim with patient details is recorded
in the tenant's own append-only, hash-chained log (``<workspace>/audit/access.jsonl``): who, what, which record,
when, and the status. The request body and the response are never recorded, so the log itself holds no clinical text.
Admins read it at ``GET /audit/access``; any edit to the file breaks the chain and the endpoint says so.
"""
from __future__ import annotations

import re
from pathlib import Path

from .assurance.store import AssuranceStore

# (method, path pattern, subject kind). The first group is the record id.
PATTERNS: list[tuple[str, re.Pattern, str]] = [(m, re.compile(p), k) for m, p, k in [
    ("GET", r"^/encounters/([^/]+)(?:/(?:graph|audit|claim/fhir|claim/x12|edits/replay|query-thread))?$", "encounter"),
    ("POST", r"^/encounters/([^/]+)/(?:advise|query)$", "encounter"),
    ("POST", r"^/intelligence/check/([^/]+)$", "encounter"),
    ("GET", r"^/customer-config/replay/([^/]+)$", "encounter"),
    ("GET", r"^/qa/items/([^/]+)/note$", "encounter"),
    ("GET", r"^/ingest/extractions/([0-9a-f]{64})$", "document"),
    ("GET", r"^/ingest/cases/([^/]+)$", "intake_case"),
    ("GET", r"^/case/((?!lookup$)[^/]+)$", "case"),
    ("GET", r"^/rcm/claims/([^/]+)(?:/appeal-packet|/prebill)?$", "us_claim"),
    ("GET", r"^/tpa/claims/([^/]+)(?:/denial-letter|/letter/[^/]+)?$", "tpa_claim"),
]]


def subject(method: str, path: str) -> tuple[str, str] | None:
    for m, rx, kind in PATTERNS:
        if m == method:
            hit = rx.match(path)
            if hit:
                return kind, hit.group(1)
    return None


def log(root: Path) -> AssuranceStore:
    return AssuranceStore(root, "audit", "access.jsonl")


def record(root: Path, method: str, path: str, actor: str | None, status: int,
           subject_of: tuple[str, str] | None = None) -> dict | None:
    """`subject_of` names the record for a path the patterns above do not cover: a sending system reading back the
    codes of a message it sent (inbound_api.py), where the record is the encounter and not the id in the address."""
    s = subject_of or subject(method, path)
    if s is None:
        return None  # refused and failed requests are recorded too: an attempt to read a record is worth knowing
    return log(root).append("access", {"actor": (actor or "unknown").lower(), "method": method, "path": path,
                                       "subject": s[0], "record": s[1], "status": status})


def query(root: Path, record_id: str | None = None, actor: str | None = None, limit: int = 500) -> dict:
    store = log(root)
    chain = store.verify()
    rows = [e for e in store.entries("access") if (record_id is None or e["record"] == record_id)
            and (actor is None or e["actor"] == actor.lower())]
    return {"entries": rows[-limit:], "matched": len(rows), "chain": chain}
