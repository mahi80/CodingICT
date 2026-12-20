"""Using the customer configuration: what was in force on a date, and what it says about one claim.

A snapshot names the exact published records in force for a date of service, with a fingerprint. An encounter and a
claim keep their snapshot, so an old decision can be replayed against the same records even after newer versions are
published or a record is retired. Lookups never guess: a payer or provider is found by an exact identifier or an
exact (case-insensitive) name, or not at all.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

from ..once import built_once
from ..policies.registry import EFFECTIVE_STATUSES, RegistryError
from .registry import FILE, MARKETS, ConfigRegistry, norm_code, norm_name


@built_once
@lru_cache(maxsize=64)
def _registry(root: str) -> ConfigRegistry:
    return ConfigRegistry(root)


def registry(root: Path | str) -> ConfigRegistry:
    """One registry object per workspace, so its lock is shared by every request in this process."""
    return _registry(str(root))


def markets_of(root: Path | str) -> tuple[str, ...]:
    """The markets this workspace works in. With no market chosen, records of both markets apply."""
    from .. import market
    m = market.get(Path(root))["market"]
    return (m,) if m in MARKETS else MARKETS


def _hash(content: dict) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def fingerprint(records: list[dict]) -> str:
    """Stable for the same set of record versions; changes when any record or its content changes."""
    rows = sorted((r["record_id"], _hash(r.get("content") or {})) for r in records)
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()[:16]


def effective(root: Path | str, as_of: str | None = None, kind: str | None = None,
              market: str | None = None) -> list[dict]:
    """Published records in force on `as_of` (today when omitted) for this workspace's market(s)."""
    if not (Path(root) / FILE).exists():
        return []
    reg = registry(root)
    out: list[dict] = []
    for m in ((market,) if market else markets_of(root)):
        out.extend(r for r in reg.effective(m, as_of) if kind is None or r["kind"] == kind)
    return sorted(out, key=lambda r: r["record_id"])


def snapshot(root: Path | str, as_of: str | None = None) -> dict | None:
    """{as_of, records: [record ids], fingerprint} for the date, or None when nothing is configured."""
    day = as_of or dt.date.today().isoformat()
    records = effective(root, day)
    if not records:
        return None
    return {"as_of": day, "records": [r["record_id"] for r in records], "fingerprint": fingerprint(records)}


def load(root: Path | str, record_ids: list[str], expect: str | None = None) -> list[dict]:
    """The exact record versions a snapshot named. Raises if one is missing, was never published, or (with `expect`)
    the content no longer matches the snapshot's fingerprint, since published records must not change."""
    if not record_ids:
        return []
    reg = registry(root)
    out = []
    for rid in record_ids:
        try:
            rec = reg.get(rid)
        except KeyError:
            raise RegistryError(f"configuration record {rid} no longer exists") from None
        if rec["record_id"] != rid or rec["status"] not in EFFECTIVE_STATUSES:
            raise RegistryError(f"configuration record {rid} is not a published version")
        out.append(rec)
    if expect and fingerprint(out) != expect:
        raise RegistryError("the configuration records differ from the snapshot: a published record was changed")
    return out


# ------------------------------------------------------------------------------------------------ conventions

def convention_holds(records: list[dict], codes: list[str], text: str) -> list[dict]:
    """Every convention among `records` that says this claim must be seen by a coder, with the reason shown to them."""
    out = []
    plain = [norm_code(c) for c in codes or []]
    for r in records:
        if r.get("kind") != "convention":
            continue
        c = r.get("content") or {}
        hit: list[str] = []
        if c.get("type") == "never_auto_code":
            hit = sorted({codes[i] for i, p in enumerate(plain) if any(p.startswith(x) for x in c["code_prefixes"])})
        elif c.get("type") == "review_when_note_mentions":
            hit = [p for p in c["phrases"] if re.search(r"(?<!\w)" + re.escape(p) + r"(?!\w)", text or "", re.IGNORECASE)]
        if hit:
            what = "codes " + ", ".join(hit) if c["type"] == "never_auto_code" else "the note mentions " + ", ".join(
                f"'{h}'" for h in hit)
            out.append({"source": "customer_convention", "record": r["record_id"], "queue": c.get("queue"),
                        "matched": hit, "reason": f"Customer convention {r['record_id']}: {c['reason']} ({what})"})
    return out


def holds(root: Path | str | None, snap: dict | None, codes: list[str], text: str) -> list[dict]:
    """Convention holds for a claim, from the records its snapshot named. A snapshot that can no longer be loaded
    holds the claim too: it must not be finalized on rules nobody can see."""
    if root is None or not snap or not snap.get("records"):
        return []
    try:
        records = load(root, snap["records"], snap.get("fingerprint"))
    except RegistryError as e:
        return [{"source": "customer_convention", "record": None, "queue": None, "matched": [],
                 "reason": f"Customer configuration could not be read ({e}); a coder must review this claim"}]
    return convention_holds(records, codes, text)


def replay(root: Path | str, snap: dict | None, codes: list[str], text: str, payer_name: str | None = None) -> dict:
    """What the configuration said about a claim, worked out again from the record versions its snapshot named
    rather than from today's configuration: {records, holds, edit_pack}."""
    records = load(root, (snap or {}).get("records") or [], (snap or {}).get("fingerprint"))
    return {"records": [r["record_id"] for r in records], "holds": convention_holds(records, codes, text),
            "edit_pack": _pack(records, payer_name)}


def _pack(records: list[dict], payer_name: str | None) -> str | None:
    key = norm_name(payer_name or "")
    for r in records:
        if key and r["kind"] == "payer" and (key == norm_name(r["content"]["name"]) or key in {
                norm_name(a) for a in r["content"].get("aliases") or []}):
            return r["content"].get("edit_pack")
    return None


# ------------------------------------------------------------------------------------------------ masters

def payer_by_name(root: Path | str, name: str | None, as_of: str | None = None, market: str | None = None) -> dict | None:
    """The payer record whose name or alias equals `name` (case and spacing aside). No partial matches."""
    key = norm_name(name or "")
    if not key:
        return None
    for r in effective(root, as_of, "payer", market):
        c = r["content"]
        if key == norm_name(c["name"]) or key in {norm_name(a) for a in c.get("aliases") or []}:
            return r
    return None


def payer_by_id(root: Path | str, payer_id: str | None, as_of: str | None = None) -> dict | None:
    """The US payer record that lists this clearinghouse payer id."""
    key = str(payer_id or "").strip().upper()
    if not key:
        return None
    for r in effective(root, as_of, "payer", "US"):
        if key in (r["content"].get("payer_ids") or []):
            return r
    return None


def provider_by_npi(root: Path | str, npi: str | None, as_of: str | None = None) -> dict | None:
    key = str(npi or "").strip()
    for r in effective(root, as_of, "provider", "US"):
        if key and r["content"].get("npi") == key:
            return r
    return None


def for_us_claim(root: Path | str, claim: dict) -> dict:
    """What the masters say about a US claim, for its date of service:
    {snapshot, payer, provider, filing_limit_days, issues}. Empty when nothing is configured."""
    day = str(claim.get("service_date") or "")[:10] or None
    try:
        dt.date.fromisoformat(day or "")
    except ValueError:
        day = None
    providers = effective(root, day, "provider", "US")
    payers = effective(root, day, "payer", "US")
    out: dict = {"snapshot": None, "payer": None, "provider": None, "filing_limit_days": None, "issues": []}
    if not providers and not payers:
        return out
    used = []
    bp = claim.get("billing_provider") or {}
    if providers:
        p = provider_by_npi(root, bp.get("npi"), day)
        if p is None:
            out["issues"].append(f"billing provider NPI {bp.get('npi') or '(none)'} is not in the provider master "
                                 f"for {day or 'today'}")
        elif p["content"].get("role") == "rendering":
            out["issues"].append(f"{p['record_id']} is a rendering provider only; it cannot be the billing provider")
        else:
            out["provider"] = p["record_id"]
            used.append(p)
    payer = claim.get("payer") or {}
    if payers:
        y = payer_by_id(root, payer.get("payer_id") if isinstance(payer, dict) else None, day)
        if y is None:
            out["issues"].append(f"payer id {(payer.get('payer_id') if isinstance(payer, dict) else None) or '(none)'} "
                                 f"is not in the payer master for {day or 'today'}")
        else:
            out["payer"] = y["record_id"]
            out["filing_limit_days"] = y["content"].get("timely_filing_days")
            used.append(y)
            enrolled = (used[0]["content"].get("payer_enrolment") or []) if out["provider"] else []
            if enrolled and y["id"] not in enrolled:
                out["issues"].append(f"{out['provider']} is not enrolled with {y['id']} in the provider master")
    if used:
        out["snapshot"] = {"as_of": day or dt.date.today().isoformat(), "records": [r["record_id"] for r in used],
                           "fingerprint": fingerprint(used)}
    return out


# ------------------------------------------------------------------------------------------------ audit views

def diff(a: dict, b: dict) -> list[dict]:
    """Field-by-field changes from record version `a` to `b` (content, dates, title and source)."""
    out = []
    for key in ("title", "source", "effective_from", "effective_to"):
        if a.get(key) != b.get(key):
            out.append({"field": key, "from": a.get(key), "to": b.get(key)})
    ca, cb = a.get("content") or {}, b.get("content") or {}
    for key in sorted(set(ca) | set(cb)):
        if ca.get(key) != cb.get(key):
            out.append({"field": f"content.{key}", "from": ca.get(key), "to": cb.get(key)})
    return out


def export(root: Path | str, as_of: str | None = None) -> dict:
    """Everything in force on a date, with who wrote, reviewed and approved each record: for the customer's audit."""
    day = as_of or dt.date.today().isoformat()
    records = effective(root, day)
    keep = ("record_id", "id", "version", "kind", "market", "title", "source", "licence", "effective_from",
            "effective_to", "status", "author", "reviewer", "approver", "published_at", "supersedes", "content")
    return {"as_of": day, "markets": list(markets_of(root)), "fingerprint": fingerprint(records) if records else None,
            "counts": {k: sum(1 for r in records if r["kind"] == k) for k in ("provider", "payer", "convention")},
            "records": [{k: r.get(k) for k in keep} for r in records]}
