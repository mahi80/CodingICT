"""Read a policy schedule / endorsement text into the `policy.py` format with clause and page for every value."""
from __future__ import annotations

import re

_CLAUSE = re.compile(r"(?:clause|cl\.?|section)\s*([0-9A-Za-z][0-9A-Za-z.\-]*)", re.I)
_PAGE = re.compile(r"(?:page|pg\.?|p\.)\s*(\d+)", re.I)

_ALIASES = {
    "sum insured": "sum_insured", "sum_insured": "sum_insured",
    "used sum insured": "used_sum_insured", "used_sum_insured": "used_sum_insured",
    "room rent cap per day": "room_rent_cap_per_day",
    "room_rent_cap_per_day": "room_rent_cap_per_day",
    "room rent cap pct of si": "room_rent_cap_pct_of_si",
    "copay": "copay_pct", "co-pay": "copay_pct", "co pay": "copay_pct", "copay_pct": "copay_pct",
    "co-pay percent": "copay_pct", "copay percent": "copay_pct",
    "proportionate deduction": "proportionate_deduction",
    "proportionate_deduction": "proportionate_deduction",
    "proportionate categories": "proportionate_categories",
    "proportionate_categories": "proportionate_categories",
    "tax payable": "tax_payable", "tax_payable": "tax_payable",
    "non payable": "non_payable", "non-payable": "non_payable", "non_payable": "non_payable",
    "version": "version", "source": "source",
    "waiting days": "waiting_days", "waiting period days": "waiting_days",
}


def _num(text: str) -> float | int:
    s = str(text).strip().replace(",", "").replace("₹", "").replace("%", "").strip()
    val = float(s)
    return int(val) if val.is_integer() else val


def _parse_bool(s: str) -> bool:
    low = s.strip().lower()
    if low in ("yes", "true", "y", "1", "applicable"):
        return True
    if low in ("no", "false", "n", "0", "not applicable", "none"):
        return False
    raise ValueError(f"not a yes/no value: {s!r}")


def _parse_value(key: str, raw: str):
    s = raw.strip().strip('"').strip("'")
    if key in ("non_payable", "proportionate_categories", "conditions"):
        parts = [p.strip().strip('"').strip("'") for p in re.split(r"[;|]", s)]
        return [p for p in parts if p]
    if key in ("proportionate_deduction", "tax_payable"):
        return _parse_bool(s)
    if "%" in s:
        return float(s.replace("%", "").strip())
    try:
        return _num(s)
    except ValueError:
        return s


def _metadata(line: str, chunks_after_core: str) -> tuple[str | None, int | None]:
    search_text = chunks_after_core if chunks_after_core.strip() else line
    mc = _CLAUSE.search(search_text) or _CLAUSE.search(line)
    mp = _PAGE.search(search_text) or _PAGE.search(line)
    clause = mc.group(1).rstrip(".") if mc else None
    page = int(mp.group(1)) if mp else None
    return clause, page


def ingest_schedule(text: str, *, source: str = "schedule", default_clause: str = "schedule",
                    default_page: int = 1, base_policy: dict | None = None) -> dict:
    """Parse lines like `Sum insured: 500000 | clause 3.1 | page 1` into a policy and a provenance map."""
    policy = dict(base_policy or {})
    provenance: dict[str, dict] = {}
    for raw_line in str(text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", "--", "//")):
            continue
        parts = [p.strip() for p in line.split("|")]
        core, after = parts[0], " | ".join(parts[1:])
        if ":" in core:
            key_raw, value_raw = core.split(":", 1)
        elif "=" in core:
            key_raw, value_raw = core.split("=", 1)
        else:
            raise ValueError(f"cannot read schedule line: {line!r}")
        # Metadata may sit in trailing parentheses instead of pipe-separated chunks.
        paren = re.search(r"\(([^()]*)\)\s*$", value_raw)
        if paren and not after:
            after = paren.group(1)
            value_raw = value_raw[:paren.start()].strip()
        clause, page = _metadata(line, after)
        clause = clause or default_clause
        page = page if page is not None else default_page
        key_norm = re.sub(r"\s+", " ", key_raw.strip().lower().replace("_", " "))
        low = key_raw.strip().lower()
        sub_match = re.match(r"sub[\s-]*limit[\s:.\[]+([a-z0-9 _-]+)\]?$", low)
        if sub_match or low.startswith(("sub_limit.", "sub-limit.", "sub_limit ")):
            cat = (sub_match.group(1) if sub_match else re.sub(r"^sub[\s_-]*limit[\s:.]+", "", low)).strip(" []")
            cat = re.sub(r"\s+", "_", cat)
            val = _num(value_raw)
            policy.setdefault("sub_limits", {})[cat] = val
            provenance[f"sub_limits.{cat}"] = {"clause": clause, "page": page, "raw": line}
            continue
        key = _ALIASES.get(key_norm) or _ALIASES.get(low.replace("-", " ")) or low.replace(" ", "_")
        if key == "non_payable":
            items = _parse_value(key, value_raw)
            policy["non_payable"] = [{"match": item, "clause": clause, "page": page} for item in items]
            provenance["non_payable"] = {"clause": clause, "page": page, "raw": line}
        else:
            policy[key] = _parse_value(key, value_raw)
            provenance[key] = {"clause": clause, "page": page, "raw": line}
    if "sum_insured" not in policy:
        raise ValueError("schedule did not provide a sum insured")
    return {"policy": policy, "provenance": provenance, "source": source}
