"""Tenant market selection: pick the US or India rule pack from the tenant's market setting.

Precedence: explicit market argument > tenant setting (tenant #37 field/hook or workspace settings file) >
CODINGICT_TENANT_MARKET / CODINGICT_MARKET environment override > "US" default. Both market packs expose the
same RulePack interface; the US pack wraps the existing ICD-10-CM/edits pipeline, the India pack is in india.py.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

MARKETS = ("IN", "US")
DEFAULT_MARKET = "US"
_MARKET_ALIASES = {
    "US": ("us", "usa", "u.s.", "u.s.a.", "united states", "united states of america", "us-default"),
    "IN": ("in", "ind", "india", "bharat", "in-default"),
}


def normalize_market(market: str) -> str:
    key = " ".join(str(market or "").strip().lower().split())
    for canon, aliases in _MARKET_ALIASES.items():
        if key in aliases:
            return canon
    raise ValueError(f"Unknown market '{market}'; use one of {list(MARKETS)}")


def _read_market_setting(path: Path) -> str | None:
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8").strip()
    if path.suffix.lower() == ".json" or text.startswith("{"):
        data = json.loads(text)
        if isinstance(data, dict):
            if data.get("market"):
                return str(data["market"])
            settings = data.get("settings")
            if isinstance(settings, dict) and settings.get("market"):
                return str(settings["market"])
        return None
    return text.splitlines()[0].strip() if text else None


def _workspace_market(root) -> str | None:
    """Read the tenant's market from #37 (`codingict.market`, stored as <root>/market.json)."""
    if root is None:
        return None
    path = Path(root) / "market.json"
    if not path.is_file():
        return None
    try:
        from .. import market as market_mod
        value = market_mod.get(Path(root)).get("market")
        if value in MARKETS:
            return str(value)
        if value == "ALL":
            return None
    except Exception:
        pass
    try:
        value = _read_market_setting(path)
    except (OSError, ValueError, json.JSONDecodeError):
        value = None
    if value and value.upper() in MARKETS:
        return value.upper()
    return None


def _tenant_setting(tenant, root) -> str | None:
    """Read the tenant's market from #37 when present: dict, tenant hook, or workspace settings file."""
    if tenant is not None and not isinstance(tenant, (str, dict, bytes, os.PathLike)):
        workspace_root = getattr(tenant, "root", None)
        if workspace_root is not None:
            root = root or workspace_root
            tenant = getattr(tenant, "tenant_id", None) or getattr(tenant, "id", None)
    if isinstance(tenant, dict):
        if tenant.get("market"):
            return str(tenant["market"])
        settings = tenant.get("settings")
        if isinstance(settings, dict) and settings.get("market"):
            return str(settings["market"])
        tenant = tenant.get("tenant_id") or tenant.get("tenant") or tenant.get("id")
    if root is not None:
        value = _workspace_market(root)
        if value:
            return value
    if not tenant:
        return None
    try:
        from .. import tenant as tenant_mod
    except Exception:  # pragma: no cover - tenant module is optional
        tenant_mod = None
    if tenant_mod is not None:
        for name in ("market_for_tenant", "market_for", "tenant_market", "get_market"):
            fn = getattr(tenant_mod, name, None)
            if callable(fn):
                try:
                    value = fn(tenant)
                except Exception:
                    value = None
                if value:
                    return str(value)
    if root is not None:
        base = Path(root)
        ident = str(tenant)
        if ident not in (".", "..") and Path(ident).name == ident and "/" not in ident and "\\" not in ident:
            for p in (base / "tenants" / ident / "settings.json", base / "tenants" / ident / "tenant.json",
                      base / "tenants" / ident / "market.json", base / "tenants" / ident / "market",
                      base / "tenants.json", base / "settings.json", base / "tenant.json"):
                try:
                    value = _read_market_setting(p)
                except (OSError, ValueError, json.JSONDecodeError):
                    value = None
                if value and value.upper() != "ALL":
                    return value
    return None


def tenant_market(market: str | None = None, tenant=None, root: str | os.PathLike | None = None,
                  default: str = DEFAULT_MARKET) -> str:
    """Resolve the market code 'US' or 'IN' for a tenant (see module docstring for precedence)."""
    if market not in (None, ""):
        return normalize_market(str(market))
    from_tenant = _tenant_setting(tenant, root)
    if from_tenant and from_tenant.upper() != "ALL":
        return normalize_market(from_tenant)
    env = os.environ.get("CODINGICT_TENANT_MARKET") or os.environ.get("CODINGICT_MARKET")
    if env and env.upper() != "ALL":
        return normalize_market(env)
    return normalize_market(default)


def resolve_market(*args, **kwargs) -> str:
    return tenant_market(*args, **kwargs)


@dataclass(frozen=True)
class RulePack:
    market: str
    label: str
    currency: str
    code_system: str
    code_set_id: str
    procedure_codes: str
    rule_pack: dict
    claim_format: str
    time_limits: dict
    programs: tuple[str, ...]
    disclaimer: str
    _evaluate_fn: Callable[..., dict]
    _validate_fn: Callable[..., list]
    _package_rate_fn: Callable[..., dict | None] | None
    _status_fn: Callable[[], dict]
    _metadata_fn: Callable[[], dict]

    def metadata(self) -> dict:
        return self._metadata_fn()

    def to_dict(self) -> dict:
        return self.metadata()

    def status(self) -> dict:
        return self._status_fn()

    def evaluate(self, *args, **kwargs) -> dict:
        return self._evaluate_fn(*args, **kwargs)

    def validate_codes(self, codes, dos=None) -> list[dict]:
        if isinstance(codes, str):
            codes = [codes]
        return self._validate_fn(list(codes or []), dos)

    def package_rate(self, *args, **kwargs) -> dict | None:
        if self._package_rate_fn is None:
            raise ValueError(f"The {self.market} rule pack has no package-rate table")
        return self._package_rate_fn(*args, **kwargs)


US_METADATA = {
    "market": "US", "label": "United States", "currency": "USD",
    "code_system": "ICD-10-CM", "code_set_id": "icd10cm",
    "procedure_codes": "CPT/HCPCS (licensed; not bundled)",
    "rule_pack": {"id": "us", "version": "us-rule-pack-1"},
    "claim_format": "X12 837P via clearinghouse (outbox)",
    "programs": [],
}
US_DISCLAIMER = ("Deterministic US rule pack: ICD-10-CM code set by date of service plus the configured payer "
                 "edits. Not a guarantee of payment; payer policy and the licensed CPT/HCPCS rules still apply.")


def _us_metadata() -> dict:
    return {**US_METADATA, "time_limits": {}, "time_limits_source": "", "disclaimer": US_DISCLAIMER,
            "code_set_status": us_code_set_status()}


def us_code_set_status() -> dict:
    from .. import refdata
    try:
        from .. import codeset
        editions = [f"FY{y}" for y in codeset.available()]
    except Exception:
        editions = []
    y, codes = refdata.icd10cm()
    return {"code_set": "ICD-10-CM", "market": "US", "editions": editions,
            "newest_loaded": f"FY{y}" if y else None, "codes": len(codes),
            "note": "ICD-10-CM editions are chosen by date of service; fetch missing fiscal years with "
                    "scripts/fetch_reference_data.py."}


def validate_codes_us(codes: list[str], dos=None) -> list[dict]:
    from .. import codeset, refdata
    out = []
    for code in codes:
        if dos is not None:
            chk = codeset.check(str(code), dos)
            out.append({"code": str(code), "valid": chk.get("valid"), "billable": chk.get("billable"),
                        "edition": chk.get("edition"), "reason": chk.get("note") or chk.get("title", "")})
            continue
        valid = refdata.is_valid(str(code))
        note = "" if valid else ("not in the loaded ICD-10-CM set" if valid is False
                                 else "no ICD-10-CM set loaded; pass a date of service")
        out.append({"code": str(code), "valid": valid, "reason": note})
    return out


def evaluate_us(codes, em=None, text: str = "", procedures=None, payer: str | None = None, dos=None,
                units=None) -> dict:
    from .. import edits
    result = edits.evaluate(list(codes or []), em, text, payer, dos, procedures, units)
    result.update({"market": "US", "code_system": "ICD-10-CM", "rule_pack": dict(US_METADATA["rule_pack"]),
                   "disclaimer": US_DISCLAIMER})
    return result


def status_us() -> dict:
    from .. import edits
    return {"market": "US", "rule_pack": dict(US_METADATA["rule_pack"]), "currency": "USD",
            "code_system": us_code_set_status(), "edits": edits.catalog()}


def rule_pack_for_market(market: str) -> RulePack:
    code = normalize_market(market)
    if code == "US":
        return RulePack(
            market="US", label=US_METADATA["label"], currency="USD", code_system="ICD-10-CM",
            code_set_id="icd10cm", procedure_codes=US_METADATA["procedure_codes"],
            rule_pack=dict(US_METADATA["rule_pack"]), claim_format=US_METADATA["claim_format"],
            time_limits={}, programs=(), disclaimer=US_DISCLAIMER,
            _evaluate_fn=evaluate_us, _validate_fn=validate_codes_us, _package_rate_fn=None,
            _status_fn=status_us, _metadata_fn=_us_metadata,
        )
    from . import india
    meta = india.metadata()
    return RulePack(
        market="IN", label=meta["label"], currency=meta["currency"], code_system=meta["code_system"],
        code_set_id=meta["code_set_id"], procedure_codes=meta["procedure_codes"],
        rule_pack=dict(meta["rule_pack"]), claim_format=meta["claim_format"],
        time_limits=dict(meta["time_limits"]), programs=tuple(meta["programs"]), disclaimer=meta["disclaimer"],
        _evaluate_fn=india.evaluate, _validate_fn=india.validate_codes, _package_rate_fn=india.package_rate,
        _status_fn=india.status, _metadata_fn=india.metadata,
    )


def pack_for_market(market: str) -> RulePack:
    return rule_pack_for_market(market)


def rule_pack_for_id(rule_pack_id: str) -> RulePack:
    """Load the pack named by #37's profile.rule_pack (in-default / us-default)."""
    return rule_pack_for_market(rule_pack_id)


def rule_pack_for_tenant(tenant=None, root: str | os.PathLike | None = None, market: str | None = None) -> RulePack:
    """Resolve the tenant's market setting (#37) and return the matching rule pack."""
    return rule_pack_for_market(tenant_market(market=market, tenant=tenant, root=root))
