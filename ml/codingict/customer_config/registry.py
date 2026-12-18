"""Customer configuration records: provider master, payer master and coding conventions.

Each record follows the policy registry's lifecycle (`policies/registry.py`): draft -> review -> approved -> published,
with a reviewer and an approver other than the author, an effective-date window, and immutable published versions. A
change is a new version (`revise`). What a record may contain is checked here, per kind, so a published record is
always something the product can act on. Free-text rules that nothing enforces are not accepted as conventions.
"""
from __future__ import annotations

import re
from pathlib import Path

from ..policies.registry import RegistryError, RuleRegistry

KINDS = ("provider", "payer", "convention")
MARKETS = ("US", "IN")
CONVENTION_TYPES = ("never_auto_code", "review_when_note_mentions")
DEFAULT_LICENCE = "customer-supplied"
FILE = "customer_config.json"
OPEN = ("draft", "review", "approved", "published")

_TAXONOMY = re.compile(r"^[0-9A-Z]{9}X$")
_PAYER_ID = re.compile(r"^[A-Za-z0-9]{2,15}$")
_PREFIX = re.compile(r"^[A-Z][0-9A-Z]{0,6}$")
_QUEUE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_STATE = re.compile(r"^[A-Z]{2}$")
_ZIP = re.compile(r"^\d{5}(\d{4})?$")
_SLUG = re.compile(r"[^a-z0-9]+")


def slug(text: str, limit: int = 60) -> str:
    return _SLUG.sub("-", str(text or "").lower()).strip("-")[:limit] or "x"


def norm_name(text: str) -> str:
    """How payer names and aliases are compared: case and spacing do not matter."""
    return " ".join(str(text or "").lower().split())


def norm_code(code: str) -> str:
    return str(code or "").upper().replace(".", "").strip()


class _Check:
    """Collects every problem with a record, so the author sees them all at once."""

    def __init__(self, content: dict, allowed: set[str]):
        self.c = content
        self.problems: list[str] = []
        unknown = sorted(set(content) - allowed)
        if unknown:
            self.problems.append(f"unknown field(s): {', '.join(unknown)}")

    def text(self, key: str, lo: int = 1, hi: int = 120, required: bool = False) -> str | None:
        v = self.c.get(key)
        if v in (None, ""):
            if required:
                self.problems.append(f"{key} is required")
            return None
        if not isinstance(v, str) or not (lo <= len(v.strip()) <= hi):
            self.problems.append(f"{key} must be text of {lo} to {hi} characters")
            return None
        return v.strip()

    def strings(self, key: str, hi_items: int, lo: int = 1, hi: int = 120, required: bool = False) -> list[str]:
        v = self.c.get(key)
        if v in (None, []):
            if required:
                self.problems.append(f"{key} needs at least one entry")
            return []
        if not isinstance(v, list) or len(v) > hi_items or not all(
                isinstance(x, str) and lo <= len(x.strip()) <= hi for x in v):
            self.problems.append(f"{key} must be a list of up to {hi_items} texts of {lo} to {hi} characters")
            return []
        out: list[str] = []
        for x in (s.strip() for s in v):
            if x not in out:
                out.append(x)
        return out

    def done(self, cleaned: dict) -> dict:
        if self.problems:
            raise RegistryError("; ".join(self.problems))
        return {k: v for k, v in cleaned.items() if v not in (None, [], {})}


def _address(v, problems: list[str], key: str = "address") -> dict | None:
    if v in (None, {}):
        return None
    if not isinstance(v, dict):
        problems.append(f"{key} must have line, city, state and zip")
        return None
    out = {k: str(v.get(k) or "").strip()[:120] for k in ("line", "city", "state", "zip")}
    out["state"], out["zip"] = out["state"].upper(), out["zip"].replace("-", "")
    if not out["line"] or not out["city"] or not _STATE.match(out["state"]) or not _ZIP.match(out["zip"]):
        problems.append(f"{key} needs a line, a city, a two-letter state and a 5 or 9 digit zip")
        return None
    return out


def _provider(market: str, content: dict) -> dict:
    if market == "IN":
        k = _Check(content, {"name", "registration_no", "specialty", "notes"})
        return k.done({"name": k.text("name", required=True), "registration_no": k.text("registration_no", hi=60),
                       "specialty": k.text("specialty", hi=80), "notes": k.text("notes", hi=2000)})
    from ..rcm.x12 import npi_valid
    k = _Check(content, {"name", "npi", "role", "taxonomy", "tax_id", "credentials", "specialty", "address",
                         "locations", "payer_enrolment", "notes"})
    npi = str(content.get("npi") or "").strip()
    if not npi_valid(npi):
        k.problems.append("npi must be a 10-digit NPI with a valid check digit")
    role = str(content.get("role") or "both").strip().lower()
    if role not in ("billing", "rendering", "both"):
        k.problems.append("role must be billing, rendering or both")
    taxonomy = str(content.get("taxonomy") or "").strip().upper() or None
    if taxonomy and not _TAXONOMY.match(taxonomy):
        k.problems.append("taxonomy must be a 10-character provider taxonomy code ending in X")
    tax_id = re.sub(r"[\s-]", "", str(content.get("tax_id") or "")) or None
    if tax_id and not re.fullmatch(r"\d{9}", tax_id):
        k.problems.append("tax_id must be 9 digits")
    locations = []
    raw = content.get("locations") or []
    if not isinstance(raw, list) or len(raw) > 50:
        k.problems.append("locations must be a list of up to 50 places")
        raw = []
    for i, loc in enumerate(raw):
        if not isinstance(loc, dict) or not str(loc.get("name") or "").strip():
            k.problems.append(f"locations[{i}] needs a name")
            continue
        pos = str(loc.get("place_of_service") or "").strip()
        if pos and not re.fullmatch(r"\d{2}", pos):
            k.problems.append(f"locations[{i}].place_of_service must be two digits")
        locations.append({kk: vv for kk, vv in {
            "name": str(loc["name"]).strip()[:120], "place_of_service": pos or None,
            "address": _address(loc.get("address"), k.problems, f"locations[{i}].address")}.items() if vv})
    return k.done({
        "name": k.text("name", required=True), "npi": npi, "role": role, "taxonomy": taxonomy, "tax_id": tax_id,
        "credentials": k.text("credentials", hi=40), "specialty": k.text("specialty", hi=80),
        "address": _address(content.get("address"), k.problems), "locations": locations,
        "payer_enrolment": [x.lower() for x in k.strings("payer_enrolment", 200, hi=80)],
        "notes": k.text("notes", hi=2000)})


def _payer(market: str, content: dict) -> dict:
    us = market == "US"
    k = _Check(content, {"name", "aliases", "plan_types", "notes"} | (
        {"payer_ids", "edit_pack", "timely_filing_days"} if us else set()))
    payer_ids = [x.upper() for x in k.strings("payer_ids", 20, lo=2, hi=15)] if us else []
    if any(not _PAYER_ID.match(x) for x in payer_ids):
        k.problems.append("payer_ids must be 2 to 15 letters or digits each")
    pack = None
    days = None
    if us:
        pack = str(content.get("edit_pack") or "").strip().lower() or None
        if pack:
            from ..edits import PAYERS
            if pack not in PAYERS:
                k.problems.append(f"edit_pack must be one of {sorted(PAYERS)}")
        days = content.get("timely_filing_days")
        if days is not None and (isinstance(days, bool) or not isinstance(days, int) or not 30 <= days <= 1095):
            k.problems.append("timely_filing_days must be a whole number from 30 to 1095")
    return k.done({"name": k.text("name", required=True), "aliases": k.strings("aliases", 30),
                   "payer_ids": payer_ids, "edit_pack": pack, "plan_types": k.strings("plan_types", 20, hi=40),
                   "timely_filing_days": days, "notes": k.text("notes", hi=2000)})


def _convention(market: str, content: dict) -> dict:
    kind = str(content.get("type") or "").strip()
    if kind not in CONVENTION_TYPES:
        raise RegistryError(f"type must be one of {', '.join(CONVENTION_TYPES)}: a convention has to be something the "
                            "product can enforce")
    k = _Check(content, {"type", "reason", "queue"} | (
        {"code_prefixes"} if kind == "never_auto_code" else {"phrases"}))
    out: dict = {"type": kind, "reason": k.text("reason", lo=3, hi=300, required=True)}
    queue = str(content.get("queue") or "").strip() or None
    if queue and not _QUEUE.match(queue):
        k.problems.append("queue must be a short lower-case name (letters, digits, '-' or '_')")
    out["queue"] = queue
    if kind == "never_auto_code":
        prefixes = [norm_code(x) for x in k.strings("code_prefixes", 50, hi=8, required=True)]
        if any(not _PREFIX.match(x) for x in prefixes):
            k.problems.append("code_prefixes must be the start of an ICD-10 code, such as F, F10 or F10.2")
        out["code_prefixes"] = sorted(set(prefixes))
    else:
        out["phrases"] = k.strings("phrases", 30, lo=3, hi=80, required=True)
    return k.done(out)


VALIDATORS = {"provider": _provider, "payer": _payer, "convention": _convention}


def validate(kind: str, market: str, content: dict) -> dict:
    """The cleaned content of a record, or RegistryError listing everything wrong with it."""
    if kind not in VALIDATORS:
        raise RegistryError(f"kind must be one of {', '.join(KINDS)}")
    if market not in MARKETS:
        raise RegistryError(f"market must be one of {', '.join(MARKETS)}")
    if not isinstance(content, dict):
        raise RegistryError("content must be an object")
    return VALIDATORS[kind](market, content)


def default_id(kind: str, market: str, content: dict, title: str) -> str:
    if kind == "provider" and market == "US" and content.get("npi"):
        return f"npi-{content['npi']}"
    prefix = {"provider": "provider", "payer": "payer", "convention": "conv"}[kind]
    return f"{prefix}-{market.lower()}-{slug(content.get('name') or title or content.get('reason'), 40)}"[:80]


class ConfigRegistry(RuleRegistry):
    """One file per workspace. Published records are immutable; `effective()` answers for one market and one date."""

    def __init__(self, root: Path | str):
        super().__init__(Path(root) / FILE)

    def _validate_content(self, rec: dict) -> None:
        if not str(rec.get("licence") or rec.get("license") or "").strip():
            rec["licence"] = DEFAULT_LICENCE
        if not str(rec.get("title") or rec.get("name") or "").strip() and isinstance(rec.get("content"), dict):
            rec["title"] = rec["content"].get("name") or rec["content"].get("reason") or ""
        super()._validate_content(rec)
        rec["content"] = validate(rec["kind"], rec["market"], rec.get("content") or {})

    def _clashes(self, rec_id: str, kind: str, market: str, content: dict) -> None:
        """Two open records must not claim the same NPI, clearinghouse payer id or payer name: a lookup would be
        ambiguous."""
        for other in self._read():
            if other["id"] == rec_id or other["kind"] != kind or other["market"] != market \
                    or other["status"] not in OPEN:
                continue
            oc = other.get("content") or {}
            if kind == "provider" and content.get("npi") and oc.get("npi") == content["npi"]:
                raise RegistryError(f"NPI {content['npi']} is already in the provider master as {other['id']}")
            if kind == "payer":
                ids = set(content.get("payer_ids") or []) & set(oc.get("payer_ids") or [])
                if ids:
                    raise RegistryError(f"payer id {min(ids)} already belongs to {other['id']}")
                mine = {norm_name(content.get("name"))} | {norm_name(a) for a in content.get("aliases") or []}
                theirs = {norm_name(oc.get("name"))} | {norm_name(a) for a in oc.get("aliases") or []}
                if mine & theirs:
                    raise RegistryError(f"the name {min(mine & theirs)!r} already belongs to {other['id']}")

    def create_draft(self, rule: dict, author: str, rule_id: str | None = None, version: str | None = None) -> dict:
        if not isinstance(rule, dict):
            raise RegistryError("the record must be an object")
        raw = dict(rule)
        kind, market = str(raw.get("kind") or "").strip(), str(raw.get("market") or "").strip().upper()
        content = validate(kind, market, raw.get("content") if isinstance(raw.get("content"), dict) else {})
        raw.update(kind=kind, market=market, content=content)
        rid = (rule_id or raw.get("id") or default_id(kind, market, content, str(raw.get("title") or ""))).lower()
        with self._lock:
            self._clashes(rid, kind, market, content)
            return super().create_draft(raw, author, rule_id=rid, version=version)

    def revise(self, published_ref: str, rule: dict | None = None, author: str = "",
               version: str | None = None) -> dict:
        """A new draft version. It must say when it takes effect, and that must be after the current version did:
        otherwise it could never be published."""
        old = self.get(published_ref)
        changes = dict(rule or {})
        if "kind" in changes or "market" in changes:
            raise RegistryError("the kind and market of a record cannot change; retire it and create another")
        start = str(changes.get("effective_from") or "")
        if not start or start <= old["effective_from"]:
            raise RegistryError(f"a new version needs an effective_from after {old['effective_from']}, when the "
                                "current version took effect")
        changes.setdefault("effective_to", None)
        return super().revise(published_ref, changes, author=author, version=version)

    def update_draft(self, ref: str, *, author: str | None = None, **changes) -> dict:
        if "kind" in changes:
            raise RegistryError("the kind of a record cannot change; retire it and create another")
        with self._lock:
            rec = self.get(ref)
            if "content" in changes:
                self._clashes(rec["id"], rec["kind"], rec["market"],
                              validate(rec["kind"], rec["market"], changes["content"] or {}))
            return super().update_draft(ref, author=author, **changes)
