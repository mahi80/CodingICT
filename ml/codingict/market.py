"""Market setting per tenant: US or India (IN). It decides the code set, claim format, time limits, privacy law,
currency and which screens the tenant sees. Unset means "ALL": every screen shows, as before this setting existed.

The setting is stored in the tenant's own workspace (market.json), so each tenant picks its own market. The rule pack
id names what the policies package should load for that market; until a pack is published the profile says so.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

MARKETS = ("US", "IN")

PROFILES = {
    "US": {
        "name": "United States", "currency": "USD", "locale": "en-US",
        "diagnosis_codes": "ICD-10-CM", "procedure_codes": "CPT and HCPCS", "rule_pack": "us-default",
        "claim_formats": ["X12 837P", "FHIR R4 Claim"], "privacy": "HIPAA, with a business associate agreement",
        "time_limits": [{"step": "Claim filed (Medicare)", "limit": "12 months from the date of service"}],
        "screens": ["/flows", "/data", "/", "/cases", "/run", "/rcm", "/queue", "/qa", "/intelligence", "/metrics", "/learning",
                    "/showcase"],
        "readiness": [
            {"item": "ICD-10-CM code set by date of service", "status": "built"},
            {"item": "CPT and HCPCS", "status": "partial", "note": "needs an AMA licence for full CPT"},
            {"item": "Complete 837P with a structural validator", "status": "built"},
            {"item": "999, 277CA and 835 reading, denial work list, corrected claims, appeals", "status": "built"},
            {"item": "Live clearinghouse connection", "status": "not_built", "note": "a labelled sandbox answers until an account is connected"},
        ],
    },
    "IN": {
        "name": "India", "currency": "INR", "locale": "en-IN",
        "diagnosis_codes": "WHO ICD-10", "procedure_codes": "PM-JAY health benefit packages and CGHS rates",
        "rule_pack": "in-default", "claim_formats": ["NHCX FHIR (national health claims exchange)"],
        "privacy": "Digital Personal Data Protection Act 2023; data held in India",
        "time_limits": [{"step": "Cashless decision", "limit": "1 hour (IRDAI)"},
                        {"step": "Final authorisation at discharge", "limit": "3 hours (IRDAI)"}],
        "screens": ["/flows", "/data", "/", "/cases", "/run", "/billing", "/tpa", "/queue", "/qa", "/intelligence", "/metrics",
                    "/learning", "/showcase"],
        "readiness": [
            {"item": "Cashless claims with IRDAI time limits", "status": "built"},
            {"item": "Waiting-period and pre-existing-disease check", "status": "built"},
            {"item": "Bill reading, checks and policy estimate", "status": "built"},
            {"item": "WHO ICD-10 code set", "status": "partial",
             "note": "starter subset bundled; load the full WHO files under data/reference/who_icd10/"},
            {"item": "Package rates (PM-JAY, CGHS)", "status": "partial",
             "note": "illustrative demo rows until the official schedules are loaded with scripts/import_india_rates.py"},
            {"item": "Reimbursement claims (patient pays, then claims)", "status": "built"},
            {"item": "NHCX claim bundle (FHIR, NRCeS profiles)", "status": "partial",
             "note": "built and checked on each cashless claim; not sent: NHCX needs participant registration"},
            {"item": "ABHA number and address", "status": "partial",
             "note": "read from documents and used to match cases"},
            {"item": "Sending claims over NHCX", "status": "not_built", "note": "needs NHCX participant registration"},
            {"item": "ABHA verification with ABDM", "status": "not_built", "note": "needs ABDM sandbox registration"},
            {"item": "Claim-file checklist and missing-document letters", "status": "built"},
        ],
    },
}


def _path(root: Path) -> Path:
    return Path(root) / "market.json"


def get(root: Path) -> dict:
    p = _path(root)
    if p.exists():
        rec = json.loads(p.read_text())
    else:
        env = os.environ.get("CODINGICT_MARKET", "").upper()
        rec = {"market": env if env in MARKETS else "ALL", "set_by": "default", "at": None}
    m = rec["market"]
    out = {**rec, "profile": PROFILES.get(m)}
    if m == "ALL":
        out["screens"] = None
        out["note"] = "No market chosen: every screen shows. An admin can pick US or India."
    else:
        out["screens"] = PROFILES[m]["screens"]
    return out


def set_market(root: Path, market: str, actor: str | None) -> dict:
    m = (market or "").upper()
    if m not in MARKETS + ("ALL",):
        raise ValueError("market must be US, IN or ALL")
    _path(root).write_text(json.dumps({"market": m, "set_by": actor or "local-user", "at": time.time()}))
    return get(root)


# API prefixes that belong to one market. Hiding a screen is not enough: an organisation set to one market must not be
# able to call the other market's claim endpoints either, by URL or by script.
MARKET_ONLY = {"/rcm": "US", "/tpa": "IN"}


def blocks(root: Path, path: str) -> str | None:
    """A refusal message when `path` belongs to a market this organisation has not chosen, else None."""
    for prefix, owner in MARKET_ONLY.items():
        if path == prefix or path.startswith(prefix + "/"):
            chosen = get(root)["market"]
            if chosen not in ("ALL", owner):
                return (f"{PROFILES[owner]['name']} claims are off for this organisation (market: "
                        f"{PROFILES[chosen]['name']}); an admin can change the market")
    return None
