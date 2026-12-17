"""Rule registry: lifecycle, provenance, effective dates and market isolation for policy rules.

Every rule record carries its market, source, licence, author, reviewer, approver, status and
effective-date window. A published record is immutable; a change is a new version created through
``revise`` and published only after independent review and approval.

Market lookup is strict. ``effective(market, as_of)`` only returns records whose market equals the
requested market; if that market has no effective rule it returns an empty list (or ``resolve``
raises ``NoEffectiveRule``), never another market's rules. ``as_of`` evaluates the effective-date
window only, so histories can be replayed after a rule is superseded or retired.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import re
import threading
from pathlib import Path

from .markets import normalize_market

STATUSES = ("draft", "review", "approved", "published", "superseded", "retired")
EFFECTIVE_STATUSES = ("published", "superseded", "retired")
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
_VERSION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$")


class RegistryError(ValueError):
    pass


class RuleImmutableError(RegistryError):
    pass


class RuleApprovalError(RegistryError):
    pass


class NoEffectiveRule(RegistryError):
    pass


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise RegistryError(f"{field} is required")
    return value.strip()


def _iso(value, field: str, required: bool = True) -> str | None:
    if value in (None, ""):
        if required:
            raise RegistryError(f"{field} is required (YYYY-MM-DD)")
        return None
    day = value.isoformat() if isinstance(value, dt.date) else str(value).strip()
    try:
        dt.date.fromisoformat(day)
    except ValueError as e:
        raise RegistryError(f"{field} must be an ISO date (YYYY-MM-DD)") from e
    return day


def _same(a: str | None, b: str | None) -> bool:
    return (a or "").strip().lower() == (b or "").strip().lower()


def _version_key(version: str):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"([0-9]+)", version) if p != ""]


class RuleRegistry:
    def __init__(self, path: Path | str):
        p = Path(path)
        self.path = p if p.suffix.lower() == ".json" else p / "rule_registry.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ persistence
    def _read(self) -> list[dict]:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding="utf-8"))
        records = data.get("records") if isinstance(data, dict) else data
        if not isinstance(records, list):
            raise RegistryError("rule registry file is malformed")
        return records

    def _write(self, records: list[dict]) -> None:
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps({"schema": 1, "records": records}, indent=2, sort_keys=True),
                       encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def _copy(rec: dict | None) -> dict | None:
        return copy.deepcopy(rec) if rec is not None else None

    def _find(self, ref: str, records: list[dict] | None = None) -> dict | None:
        ref = str(ref or "").strip()
        records = self._read() if records is None else records
        for rec in records:
            if rec["record_id"] == ref:
                return rec
        matches = [r for r in records if r["id"] == ref]
        if not matches:
            return None
        return max(matches, key=lambda r: (_version_key(r["version"]), r.get("created_at") or ""))

    def _require(self, ref: str, records: list[dict] | None = None) -> dict:
        rec = self._find(ref, records)
        if rec is None:
            raise KeyError(f"unknown rule {ref!r}")
        return rec

    # ------------------------------------------------------------------ reads
    def get(self, ref: str) -> dict:
        with self._lock:
            return self._copy(self._require(ref)) or {}

    def all(self, market: str | None = None, status: str | None = None) -> list[dict]:
        code = normalize_market(market) if market else None
        if status is not None and status not in STATUSES:
            raise RegistryError(f"status must be one of {STATUSES}")
        with self._lock:
            rows = self._read()
        if code:
            rows = [r for r in rows if r.get("market") == code]
        if status:
            rows = [r for r in rows if r.get("status") == status]
        return copy.deepcopy(sorted(rows, key=lambda r: (r["id"], _version_key(r["version"]))))

    def published(self, market: str | None = None) -> list[dict]:
        return self.all(market=market, status="published")

    def effective(self, market: str, as_of=None, rule_id: str | None = None) -> list[dict]:
        """Published/superseded/retired rules for exactly ``market`` in force on ``as_of``."""
        code = normalize_market(market)
        day = _iso(as_of, "as_of") if as_of not in (None, "") else dt.date.today().isoformat()
        with self._lock:
            rows = self._read()
        out = []
        for r in rows:
            if r.get("market") != code or r.get("status") not in EFFECTIVE_STATUSES:
                continue
            if rule_id is not None and r.get("id") != rule_id:
                continue
            if r["effective_from"] > day:
                continue
            if r.get("effective_to") and day > r["effective_to"]:
                continue
            out.append(copy.deepcopy(r))
        return sorted(out, key=lambda r: (r["id"], _version_key(r["version"])))

    def resolve(self, market: str, as_of=None, rule_id: str | None = None, require: bool = False) -> dict:
        """Strict market resolution. Never falls back to another market's rules."""
        code = normalize_market(market)
        day = _iso(as_of, "as_of") if as_of not in (None, "") else dt.date.today().isoformat()
        rules = self.effective(code, day, rule_id=rule_id)
        if require and not rules:
            label = f" rule {rule_id!r}" if rule_id else " rules"
            raise NoEffectiveRule(f"no effective{label} for market {code} on {day}")
        return {"market": code, "as_of": day, "rules": rules, "fallback": False}

    def status(self) -> dict:
        with self._lock:
            rows = self._read()
        by_market: dict[str, dict[str, int]] = {}
        for r in rows:
            by_market.setdefault(r["market"], {}).setdefault(r["status"], 0)
            by_market[r["market"]][r["status"]] += 1
        return {"records": len(rows), "by_market": by_market,
                "markets": sorted(by_market), "statuses": list(STATUSES)}

    # ------------------------------------------------------------------ lifecycle
    def _validate_dates(self, rec: dict) -> None:
        start = _iso(rec.get("effective_from"), "effective_from")
        end = _iso(rec.get("effective_to"), "effective_to", required=False)
        if end is not None and end < start:
            raise RegistryError("effective_to must not be before effective_from")
        rec["effective_from"], rec["effective_to"] = start, end

    def _validate_content(self, rec: dict) -> None:
        rec["market"] = normalize_market(_text(rec.get("market"), "market"))
        rec["source"] = _text(rec.get("source"), "source")
        licence = rec.get("licence", rec.get("license"))
        rec["licence"] = _text(licence, "licence")
        rec.pop("license", None)
        rec["title"] = _text(rec.get("title") or rec.get("name"), "title")
        rec["kind"] = _text(rec.get("kind") or "rule", "kind")
        self._validate_dates(rec)

    def create_draft(self, rule: dict, author: str, rule_id: str | None = None, version: str | None = None) -> dict:
        if not isinstance(rule, dict):
            raise RegistryError("rule must be an object")
        author = _text(author, "author")
        raw = copy.deepcopy(rule)
        raw.pop("author", None)
        rid = rule_id or raw.get("id") or raw.get("rule_id")
        rid = _text(rid, "id").lower()
        if not _ID.match(rid):
            raise RegistryError("id must be lower-case letters, digits, '.', '_' or '-' (max 80)")
        raw["id"] = rid
        raw.pop("rule_id", None)
        if "content" not in raw:
            raw["content"] = copy.deepcopy(raw.get("body") or {})
        raw.pop("body", None)
        raw["content"] = raw.get("content") if isinstance(raw.get("content"), dict) else {}
        raw["metadata"] = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
        self._validate_content(raw)
        market = raw["market"]

        with self._lock:
            records = self._read()
            same_id = [r for r in records if r["id"] == rid]
            other_market = sorted({r["market"] for r in same_id if r["market"] != market})
            if other_market:
                raise RegistryError(
                    f"rule id {rid!r} already belongs to market {other_market[0]}; use a distinct id for {market}")
            open_rec = [r for r in same_id if r.get("status") in ("draft", "review", "approved")]
            if open_rec:
                raise RegistryError(f"rule {rid!r} already has an unpublished version {open_rec[0]['version']!r}")

            supersedes = raw.get("supersedes")
            if supersedes:
                old = self._require(supersedes, records)
                if old["id"] != rid:
                    raise RegistryError("a new version can only supersede a record with the same id")
                if old.get("status") not in ("published", "superseded"):
                    raise RegistryError("only a published version can be superseded")
                raw["supersedes"] = old["record_id"]
            if version is None:
                nums = [int(r["version"]) for r in same_id if str(r["version"]).isdigit()]
                version = str(max(nums) + 1) if nums else "1"
            version = str(version).strip()
            if not _VERSION.match(version):
                raise RegistryError("version must be letters, digits, '.', '_' or '-' (max 40)")
            record_id = f"{rid}@{version}"
            if any(r["record_id"] == record_id for r in records):
                raise RegistryError(f"rule version {record_id!r} already exists")
            now = _now()
            rec = {
                "record_id": record_id, "id": rid, "version": version, "market": market,
                "country": raw.get("country"),
                "title": raw["title"], "kind": raw["kind"], "source": raw["source"],
                "licence": raw["licence"], "effective_from": raw["effective_from"],
                "effective_to": raw["effective_to"], "author": author, "reviewer": None,
                "approver": None, "status": "draft", "content": raw["content"],
                "metadata": raw["metadata"], "supersedes": raw.get("supersedes"),
                "superseded_by": None, "created_at": now, "updated_at": now,
                "reviewed_at": None, "approved_at": None, "published_at": None,
                "retired_at": None,
            }
            records.append(rec)
            self._write(records)
            return copy.deepcopy(rec)

    def update_draft(self, ref: str, *, author: str | None = None, **changes) -> dict:
        allowed = {"title", "name", "kind", "source", "licence", "license", "effective_from", "effective_to",
                   "content", "body", "metadata", "country"}
        unknown = set(changes) - allowed
        if unknown:
            raise RegistryError(f"cannot update field(s): {sorted(unknown)}")
        with self._lock:
            records = self._read()
            rec = self._require(ref, records)
            if rec["status"] != "draft":
                raise RuleImmutableError(
                    f"rule {rec['record_id']} is {rec['status']} and immutable; create a new draft with revise()")
            if author is not None:
                rec["author"] = _text(author, "author")
            if "body" in changes:
                changes["content"] = changes.pop("body")
            for key, value in changes.items():
                if key == "name":
                    key = "title"
                elif key == "license":
                    key = "licence"
                if key == "body":
                    key = "content"
                rec[key] = copy.deepcopy(value)
            rec.pop("license", None)
            self._validate_content(rec)
            rec["updated_at"] = _now()
            self._write(records)
            return copy.deepcopy(rec)

    def submit_review(self, ref: str, reviewer: str) -> dict:
        reviewer = _text(reviewer, "reviewer")
        with self._lock:
            records = self._read()
            rec = self._require(ref, records)
            if rec["status"] != "draft":
                raise RegistryError(f"rule {rec['record_id']} is {rec['status']}, not a draft")
            if _same(reviewer, rec["author"]):
                raise RuleApprovalError("reviewer must be a different person from the author")
            rec.update(status="review", reviewer=reviewer, reviewed_at=_now(), updated_at=_now())
            self._write(records)
            return copy.deepcopy(rec)

    def approve(self, ref: str, approver: str) -> dict:
        approver = _text(approver, "approver")
        with self._lock:
            records = self._read()
            rec = self._require(ref, records)
            if rec["status"] != "review":
                raise RegistryError(f"rule {rec['record_id']} is {rec['status']}, not awaiting approval")
            if not rec.get("reviewer"):
                raise RuleApprovalError("rule has no reviewer")
            if _same(approver, rec["author"]):
                raise RuleApprovalError("approver must be a different person from the author")
            rec.update(status="approved", approver=approver, approved_at=_now(), updated_at=_now())
            self._write(records)
            return copy.deepcopy(rec)

    def publish(self, ref: str) -> dict:
        with self._lock:
            records = self._read()
            rec = self._require(ref, records)
            if rec["status"] != "approved":
                raise RegistryError(f"rule {rec['record_id']} is {rec['status']}, not approved")
            for field in ("author", "reviewer", "approver", "source", "licence", "effective_from"):
                if not rec.get(field):
                    raise RuleApprovalError(f"published rule needs {field}")
            if _same(rec["approver"], rec["author"]) or _same(rec["reviewer"], rec["author"]):
                raise RuleApprovalError("author, reviewer and approver must satisfy review separation")
            new_from = dt.date.fromisoformat(rec["effective_from"])
            now = _now()
            previous = [r for r in records
                        if r["id"] == rec["id"] and r["market"] == rec["market"]
                        and r.get("status") == "published" and r["record_id"] != rec["record_id"]]
            for old in sorted(previous, key=lambda r: r["effective_from"]):
                old_from = dt.date.fromisoformat(old["effective_from"])
                if new_from <= old_from:
                    raise RegistryError(
                        f"new version {rec['record_id']} must take effect after published version {old['record_id']}")
                old_to = old.get("effective_to")
                cap = new_from - dt.timedelta(days=1)
                if old_to is None or dt.date.fromisoformat(old_to) > cap:
                    old["effective_to"] = cap.isoformat()
                old.update(status="superseded", superseded_by=rec["record_id"], updated_at=now)
                rec["supersedes"] = rec.get("supersedes") or old["record_id"]
            rec.update(status="published", published_at=now, updated_at=now)
            self._write(records)
            return copy.deepcopy(rec)

    def revise(self, published_ref: str, rule: dict | None = None, author: str = "",
               version: str | None = None) -> dict:
        """Create a new draft version with the same id, superseding a published record."""
        if not author:
            raise RegistryError("author is required")
        with self._lock:
            old = self._copy(self._require(published_ref)) or {}
        if old.get("status") not in ("published", "superseded"):
            raise RegistryError("only a published version can be revised")
        merged = {
            "id": old["id"], "market": old["market"], "country": old.get("country"),
            "title": old["title"], "kind": old["kind"], "source": old["source"],
            "licence": old["licence"], "effective_from": old["effective_from"],
            "effective_to": old.get("effective_to"), "content": old.get("content") or {},
            "metadata": old.get("metadata") or {}, "supersedes": old["record_id"],
        }
        if rule:
            merged.update(copy.deepcopy(rule))
            if "license" in rule and "licence" not in rule:
                merged["licence"] = rule["license"]
        return self.create_draft(merged, author, rule_id=old["id"], version=version)

    def retire(self, ref: str, actor: str, reason: str = "", effective_to=None) -> dict:
        actor = _text(actor, "actor")
        with self._lock:
            records = self._read()
            rec = self._require(ref, records)
            if rec["status"] != "published":
                raise RegistryError(f"rule {rec['record_id']} is {rec['status']}; only a published rule can be retired")
            end = _iso(effective_to, "effective_to") if effective_to not in (None, "") else dt.date.today().isoformat()
            if end < rec["effective_from"]:
                raise RegistryError("effective_to must not be before effective_from")
            if rec.get("effective_to") and rec["effective_to"] < end:
                end = rec["effective_to"]
            rec.update(status="retired", effective_to=end, retired_at=_now(), updated_at=_now(),
                       metadata={**(rec.get("metadata") or {}), "retired_by": actor,
                                 "retirement_reason": reason or ""})
            self._write(records)
            return copy.deepcopy(rec)
