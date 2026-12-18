"""Payer policy engine: resolve published policy rules and estimate benefits from a bill.

The engine reads policy schedules from ``RuleRegistry`` records whose market and effective-date window
cover the service/admission date. Each policy conclusion (interpretation term, eligibility check,
calculation step, excluded line and total) carries a citation with source, version, clause and
effective date. When two applicable registered policies disagree on a term the engine does not pick
one: it returns a conflict state routed to a person and leaves the benefit calculation blocked.

The four stages stay separate in the result under ``stages``:
  policy_interpretation   what the active policy says, term by term, with citations
  eligibility             policy in force, sum insured available, waiting/pre-existing restrictions
  benefit_calculation     the deterministic bill calculation (estimate only)
  payment_authorisation   never automatic: a payer or TPA decides payment, not this engine
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
from pathlib import Path

from .. import policy as calc
from .markets import normalize_market
from .registry import NoEffectiveRule, RuleRegistry
from .rules_extra import apply_rules

POLICY_TERMS = {
    "sum_insured", "used_sum_insured", "copay_pct", "room_rent_cap_per_day",
    "room_rent_cap_pct_of_si", "proportionate_deduction", "proportionate_categories",
    "sub_limits", "non_payable", "tax_payable", "waiting_periods", "pre_existing",
    "icu_sublimit", "icu_categories", "disease_sublimits", "package_tariffs",
    "policy_start", "policy_end",
}
_IGNORED = {"_note", "source", "version", "provenance", "clauses", "payer", "product", "tenant",
            "tenant_id", "market", "title", "clause", "id", "effective_from", "effective_to"}
_RESERVED_CONTENT = {"provenance", "clauses", "payer", "product", "tenant", "tenant_id", "customer",
                     "scope", "metadata", "policy", "schedule", "clause", "eligibility",
                     "payment_authorisation", "notes"}
_STEP_TERMS = {
    "non-payable items": "non_payable", "room rent cap": "room_rent_cap_per_day",
    "proportionate deduction": "proportionate_deduction", "co-pay": "copay_pct",
    "sum insured": "sum_insured", "tax": "tax_payable", "ICU sub-limit": "icu_sublimit",
    "pre-existing disease waiting period": "pre_existing",
}
ATTRIBUTION_NOTE = ("Estimate from the policy terms supplied and the rule registry. Not a claim or payment decision: "
                    "the insurer or TPA keeps eligibility, benefit and authorisation authority.")


def _now_day() -> str:
    return dt.date.today().isoformat()


def _day(value) -> dt.date | None:
    if value in (None, ""):
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(str(value)[:10])


def _iso(value) -> str | None:
    d = _day(value)
    return d.isoformat() if d else None


def registry_path(root=None) -> Path:
    """Registry file: CODINGICT_RULE_REGISTRY, else <root>/rule_registry.json."""
    env = (os.environ.get("CODINGICT_RULE_REGISTRY") or "").strip()
    if env:
        return Path(env)
    if root is not None:
        return Path(root) / "rule_registry.json"
    return Path(__file__).resolve().parents[3] / "artifacts" / "rule_registry.json"


def get_registry(root=None) -> RuleRegistry:
    return RuleRegistry(registry_path(root))


# --------------------------------------------------------------------------- rule unpacking
def _scope_of(rec: dict, content: dict, policy: dict) -> dict:
    meta = rec.get("metadata") if isinstance(rec.get("metadata"), dict) else {}
    scope: dict = {}
    for source in (content.get("scope"), content, meta, policy):
        if not isinstance(source, dict):
            continue
        for key in ("payer", "product", "tenant", "tenant_id"):
            if key not in scope and source.get(key) not in (None, ""):
                scope["tenant" if key == "tenant_id" else key] = source[key]
    return scope


def _unpack(rec: dict) -> tuple[dict, dict, dict, dict]:
    content = rec.get("content") if isinstance(rec.get("content"), dict) else {}
    if isinstance(content.get("policy"), dict):
        policy = copy.deepcopy(content["policy"])
    elif isinstance(content.get("schedule"), dict):
        policy = copy.deepcopy(content["schedule"])
    else:
        policy = {k: copy.deepcopy(v) for k, v in content.items() if k not in _RESERVED_CONTENT}
    policy = policy if isinstance(policy, dict) else {}
    for key in ("source", "version", "provenance", "clauses"):
        policy.pop(key, None) if key in ("provenance", "clauses") else None
    meta = rec.get("metadata") if isinstance(rec.get("metadata"), dict) else {}
    prov = (content.get("provenance") or content.get("clauses") or meta.get("provenance")
            or meta.get("clauses") or {})
    if isinstance(prov, dict) and isinstance(prov.get("clauses"), dict) and "clauses" not in prov:
        prov = prov["clauses"]
    if not isinstance(prov, dict):
        prov = {}
    return policy, copy.deepcopy(prov), content, _scope_of(rec, content, policy)


def _is_policy_record(rec: dict, policy: dict, content: dict) -> bool:
    kind = str(rec.get("kind") or "").lower()
    if any(word in kind for word in ("policy", "schedule", "benefit")):
        return True
    if isinstance(content.get("policy"), dict) or isinstance(content.get("schedule"), dict):
        return True
    return bool(set(policy) & POLICY_TERMS)


def _norm_scope(value) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _scope_matches(scope: dict, *, payer=None, product=None, tenant=None) -> bool:
    for key, value in (("payer", payer), ("product", product), ("tenant", tenant)):
        if scope.get(key) not in (None, ""):
            if _norm_scope(scope[key]) != _norm_scope(value) or not _norm_scope(value):
                return False
    return True


def _canon(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        return {str(k): _canon(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple)):
        return [_canon(v) for v in value]
    if isinstance(value, str):
        return value.strip()
    return value


def _sig(value) -> str:
    return json.dumps(_canon(value), sort_keys=True, ensure_ascii=False, default=str)


def _flatten(policy: dict) -> dict:
    out: dict = {}
    for key, value in (policy or {}).items():
        if key in _IGNORED:
            continue
        if key == "sub_limits" and isinstance(value, dict):
            for cat, limit in value.items():
                out[f"sub_limits.{cat}"] = copy.deepcopy(limit)
        else:
            out[key] = copy.deepcopy(value)
    return out


def _unflatten(terms: dict) -> dict:
    out: dict = {}
    for key, value in terms.items():
        if key.startswith("sub_limits."):
            out.setdefault("sub_limits", {})[key.split(".", 1)[1]] = copy.deepcopy(value)
        else:
            out[key] = copy.deepcopy(value)
    return out


# --------------------------------------------------------------------------- citations
def _clause_lookup(prov: dict, term: str | None) -> tuple[str | None, int | None]:
    if not term or not isinstance(prov, dict):
        return None, None
    candidates = [term, term.lower(), term.replace(".", "_")]
    if "." in term:
        candidates.append(term.split(".", 1)[0])
    for key in candidates:
        if key in prov:
            value = prov[key]
            if isinstance(value, dict):
                clause = value.get("clause") or value.get("section")
                page = value.get("page")
                if clause:
                    return str(clause), int(page) if page is not None else None
            elif isinstance(value, str) and value.strip():
                return value.strip(), None
    return None, None


def _cite(rec: dict, *, clause: str | None = None, page: int | None = None) -> dict:
    meta = rec.get("metadata") if isinstance(rec.get("metadata"), dict) else {}
    effective_from = rec.get("effective_from") or rec.get("effective_date")
    out = {
        "rule_id": rec.get("id"),
        "record_id": rec.get("record_id"),
        "version": rec.get("version") or "unspecified",
        "source": rec.get("source") or "unspecified",
        "licence": rec.get("licence"),
        "clause": clause or meta.get("clause") or rec.get("clause") or "policy schedule",
        "effective_from": effective_from,
        "effective_date": effective_from,
        "effective_to": rec.get("effective_to"),
        "market": rec.get("market"),
        "title": rec.get("title"),
    }
    if page is not None:
        out["page"] = page
    return out


def _term_clause(term: str, rec: dict, prov: dict, default: str | None = None) -> tuple[str, int | None, dict]:
    clause, page = _clause_lookup(prov, term)
    if clause is None:
        clause = default or (rec.get("metadata") or {}).get("clause") or "policy schedule"
    return clause, page, _cite(rec, clause=clause, page=page)


def _merge_candidates(candidates: list[dict]) -> dict:
    """Interpret applicable rules term by term; record conflicts instead of choosing silently."""
    terms: dict = {}
    term_meta: dict[str, tuple[dict, dict]] = {}
    conflicts_by_term: dict[str, list[dict]] = {}
    sources: list[dict] = []
    for entry in candidates:
        rec, policy, prov = entry["record"], entry["policy"], entry["provenance"]
        sources.append(_cite(rec))
        for term, value in _flatten(policy).items():
            if term not in terms:
                terms[term] = value
                term_meta[term] = (rec, prov)
                continue
            if _sig(terms[term]) == _sig(value):
                continue
            rows = conflicts_by_term.setdefault(term, [])
            if not rows:
                first_rec, first_prov = term_meta[term]
                clause, page, citation = _term_clause(term, first_rec, first_prov)
                rows.append({"value": copy.deepcopy(terms[term]), "citation": citation})
            clause, page, citation = _term_clause(term, rec, prov)
            if all(_sig(r["value"]) != _sig(value) or r["citation"].get("record_id") != rec.get("record_id")
                   for r in rows):
                rows.append({"value": copy.deepcopy(value), "citation": citation})
    conflicts = [{
        "term": term,
        "reason": f"applicable policies disagree on {term}",
        "values": rows,
    } for term, rows in sorted(conflicts_by_term.items())]
    policy = _unflatten(terms)
    merged_prov: dict = {}
    for term, (rec, prov) in term_meta.items():
        clause, page = _clause_lookup(prov, term)
        if clause:
            merged_prov[term] = {"clause": clause, **({"page": page} if page is not None else {})}
    interpreted = {}
    for term, value in terms.items():
        rec, prov = term_meta[term]
        _, _, citation = _term_clause(term, rec, prov)
        interpreted[term] = {"value": copy.deepcopy(value), "citation": citation}
    return {
        "policy": policy,
        "terms": interpreted,
        "term_meta": term_meta,
        "provenance": merged_prov,
        "conflicts": conflicts,
        "sources": sources,
        "rules": [entry["record"] for entry in candidates],
    }


# --------------------------------------------------------------------------- eligibility
def _eligibility(policy: dict, interpretation: dict, *, service_day: dt.date | None,
                 admission_day: dt.date | None, policy_start: dt.date | None, items: list[dict],
                 history: dict | None) -> dict:
    term_meta = interpretation["term_meta"]
    checks: list[dict] = []

    def cite_term(term: str, clause: str | None = None) -> dict:
        meta = term_meta.get(term)
        if meta:
            rec, prov = meta
            found, page, citation = _term_clause(term, rec, prov, clause)
            return citation
        if interpretation["rules"]:
            return _cite(interpretation["rules"][0], clause=clause)
        return _cite({"source": "unspecified", "version": "unspecified"}, clause=clause)

    day = service_day or admission_day
    start = policy_start or _day(policy.get("policy_start"))
    end = _day(policy.get("policy_end"))
    active = True
    detail = "policy is active for the service date"
    if day and start and day < start:
        active, detail = False, f"service date {day} is before policy start {start}"
    elif day and end and day > end:
        active, detail = False, f"service date {day} is after policy end {end}"
    checks.append({"check": "policy_in_force", "status": "pass" if active else "fail", "detail": detail,
                   "citation": cite_term("sum_insured", clause=policy.get("eligibility_clause"))})

    si = policy.get("sum_insured")
    used = float(policy.get("used_sum_insured") or 0)
    available = float(si) - used if si is not None else None
    ok = available is not None and available > 0
    checks.append({
        "check": "sum_insured_available", "status": "pass" if ok else "fail",
        "detail": f"sum insured {float(si):,.2f} less used {used:,.2f} leaves {available:,.2f}" if available is not None
                  else "policy has no sum_insured",
        "available": available, "citation": cite_term("sum_insured",
                                                      clause=policy.get("eligibility_clause") if not ok else None),
    })

    admission = admission_day or day
    for idx, wp in enumerate(policy.get("waiting_periods") or []):
        days = wp.get("days")
        if days is None and wp.get("months") is not None:
            days = int(wp["months"]) * 30
        if days is None or start is None or admission is None:
            checks.append({"check": f"waiting_period:{wp.get('name') or wp.get('match') or idx}",
                           "status": "not_evaluated",
                           "detail": "waiting period needs admission_date and policy_start",
                           "citation": cite_term("waiting_periods", wp.get("clause"))})
            continue
        within = (admission - start).days < float(days)
        pat = wp.get("match") or "."
        matched = [i.get("description", "") for i in items if re.search(pat, str(i.get("description", "")), re.I)]
        if within and matched:
            checks.append({"check": f"waiting_period:{wp.get('name') or wp.get('match') or idx}",
                           "status": "fail",
                           "detail": f"{len(matched)} bill line(s) fall within the {days}-day waiting period "
                                     f"from policy start {start}: {matched}",
                           "matched_items": matched,
                           "citation": cite_term("waiting_periods", wp.get("clause"))})
        else:
            detail_text = (f"no bill line matches the waiting period ({days} days from {start})"
                           if within else f"admission {admission} is after the {days}-day waiting period")
            checks.append({"check": f"waiting_period:{wp.get('name') or wp.get('match') or idx}",
                           "status": "pass", "detail": detail_text,
                           "citation": cite_term("waiting_periods", wp.get("clause"))})

    pre = policy.get("pre_existing")
    if isinstance(pre, dict) and pre:
        days = pre.get("waiting_days")
        if days is None and pre.get("waiting_months") is not None:
            days = int(pre["waiting_months"]) * 30
        clause = pre.get("clause") or "pre-existing disease waiting period"
        conditions = [c for c in pre.get("conditions") or []
                      if not (isinstance(history, dict) and history.get(c) is False)]
        if days is None or start is None or admission is None:
            checks.append({"check": "pre_existing_waiting_period", "status": "not_evaluated",
                           "detail": "pre-existing waiting period needs admission_date and policy_start",
                           "citation": cite_term("pre_existing", clause)})
        elif (admission - start).days < float(days):
            matched = [i.get("description", "") for i in items
                       if any(re.search(re.escape(c), str(i.get("description", "")), re.I) for c in conditions)]
            if matched:
                checks.append({"check": "pre_existing_waiting_period", "status": "fail",
                               "detail": f"{len(matched)} bill line(s) match conditions {conditions} inside the "
                                         f"{days}-day pre-existing waiting period: {matched}",
                               "matched_items": matched,
                               "citation": cite_term("pre_existing", clause)})
            else:
                checks.append({"check": "pre_existing_waiting_period", "status": "pass",
                               "detail": f"admission {admission} is inside the {days}-day pre-existing waiting "
                                         f"period but no bill line matches {conditions}",
                               "citation": cite_term("pre_existing", clause)})
        else:
            checks.append({"check": "pre_existing_waiting_period", "status": "pass",
                           "detail": f"admission {admission} is after the {days}-day pre-existing waiting period",
                           "citation": cite_term("pre_existing", clause)})

    failed = [c for c in checks if c["status"] == "fail"]
    restricted = any(str(c["check"]).startswith(("waiting_period", "pre_existing")) for c in failed)
    return {
        "status": "eligible" if not failed else ("not_eligible" if not all(
            str(c["check"]).startswith(("waiting_period", "pre_existing")) for c in failed) else "restricted"),
        "eligible": not failed,
        "restricted": restricted,
        "checks": checks,
        "citations": [c["citation"] for c in checks],
    }


# --------------------------------------------------------------------------- conflict result
def _conflict_result(interpretation: dict, *, market: str, as_of: str, bill: dict) -> dict:
    conflicts = interpretation["conflicts"]
    reason = "; ".join(f"{c['term']}: " + ", ".join(f"{v['value']!r} ({v['citation']['source']} "
                                                     f"v{v['citation']['version']} {v['citation']['clause']})"
                                                     for v in c["values"]) for c in conflicts)
    interp = {
        "status": "conflict", "market": market, "as_of": as_of, "terms": interpretation["terms"],
        "sources": interpretation["sources"], "rules": [
            {"record_id": r.get("record_id"), "id": r.get("id"), "version": r.get("version"),
             "source": r.get("source"), "effective_from": r.get("effective_from"),
             "effective_to": r.get("effective_to"), "licence": r.get("licence")}
            for r in interpretation["rules"]],
        "conflicts": conflicts, "fallback": False,
    }
    eligibility = {"status": "blocked", "eligible": None, "restricted": None, "checks": [], "citations": [],
                   "detail": "unresolved policy conflict requires a person before eligibility is decided"}
    benefit = {"status": "blocked", "totals": None, "lines": [], "steps": [], "excluded_lines": [],
               "detail": "unresolved policy conflict requires a person before benefits are calculated",
               "citations": interpretation["sources"]}
    auth = {"status": "not_authorised", "authorised": False, "requires_human": True, "blocked_by_conflict": True,
            "detail": "no payment can be authorised while applicable policies conflict", "citations": []}
    conflict = {
        "status": "conflict", "state": "conflict", "conflict": True, "requires_human": True,
        "queue": "policy_conflict", "human_queue": "policy_conflict",
        "routed_to": {"type": "human", "queue": "policy_conflict", "assignee": None,
                      "reason": "apply the conflicting policies manually and publish one governing rule"},
        "reason": reason, "conflicts": conflicts, "conflict_terms": [c["term"] for c in conflicts],
        "market": market, "as_of": as_of,
    }
    policy_meta = {"source": "multiple conflicting policies", "version": None, "effective_from": None,
                   "effective_to": None, "effective_date": None, "sources": interpretation["sources"], "registered": True}
    return {
        "estimate": True, "label": "conflict", "status": "conflict", "state": "conflict",
        "conflict": True, "requires_human": True, "human_queue": "policy_conflict",
        "queue": "policy_conflict", "routed_to": conflict["routed_to"], "reason": reason,
        "conflicts": conflicts, "conflict_terms": [c["term"] for c in conflicts],
        "policy": policy_meta, "lines": [], "steps": [], "totals": None, "warnings": [reason],
        "excluded_lines": [], "clauses": {}, "provenance": interpretation["provenance"],
        "sources": interpretation["sources"], "citations": interpretation["sources"],
        "inputs": {"bill_items": copy.deepcopy(bill.get("items", [])), "tax": bill.get("tax"), "market": market,
                   "as_of": as_of},
        "rounding": dict(calc_rounding()), "disclaimer": calc.ADVICE,
        "stages": {"policy_interpretation": interp, "eligibility": eligibility,
                   "benefit_calculation": benefit, "payment_authorisation": auth},
        "policy_interpretation": interp, "eligibility": eligibility,
        "benefit_calculation": benefit, "payment_authorisation": auth,
    }


def calc_rounding() -> dict:
    return {"mode": "round half up, 2 decimals", "decimals": 2}


# --------------------------------------------------------------------------- estimate
def _term_for_step(step_name: str, policy: dict) -> str | None:
    if step_name in _STEP_TERMS:
        term = _STEP_TERMS[step_name]
        if step_name == "room rent cap" and "room_rent_cap_per_day" not in policy and "room_rent_cap_pct_of_si" in policy:
            term = "room_rent_cap_pct_of_si"
        return term
    if step_name.startswith("sub-limit: "):
        return "sub_limits." + step_name.split(":", 1)[1].strip()
    if step_name.startswith("disease sub-limit"):
        return "disease_sublimits"
    if step_name.startswith("package tariff"):
        return "package_tariffs"
    if step_name.startswith("waiting period"):
        return "waiting_periods"
    if step_name == "ICU sub-limit":
        return "icu_sublimit"
    return None


def _synthetic_record(policy: dict, *, market: str, as_of: str, provenance: dict | None = None,
                      rule_id: str | None = None, source: str | None = None, version: str | None = None,
                      effective_from: str | None = None, effective_to: str | None = None) -> dict:
    from datetime import date
    eff = effective_from or policy.get("effective_from") or as_of or date.today().isoformat()
    rec = {
        "record_id": rule_id or f"inline:{policy.get('version') or 'policy'}",
        "id": rule_id or "inline-policy",
        "version": version or policy.get("version") or "unspecified",
        "source": source or policy.get("source") or "inline policy schedule",
        "licence": policy.get("licence") or "unspecified",
        "effective_from": str(eff)[:10], "effective_to": str(effective_to or policy.get("effective_to"))[:10]
        if (effective_to or policy.get("effective_to")) else None,
        "market": market, "title": policy.get("title") or "Inline policy schedule",
        "kind": "policy_schedule", "metadata": {},
        "content": {"policy": copy.deepcopy(policy),
                    "provenance": copy.deepcopy(provenance or policy.get("provenance")
                                                or policy.get("clauses") or {})},
    }
    return rec


def _enrich_result(raw: dict, interpretation: dict, policy: dict, *, market: str, as_of: str) -> tuple[list, list]:
    term_meta = interpretation["term_meta"]
    rules = interpretation["rules"]
    primary = rules[0] if rules else {"source": "unspecified", "version": "unspecified"}
    default_clause = (primary.get("metadata") or {}).get("clause") or "policy schedule"

    def cite_step(step: dict) -> dict:
        name = str(step.get("step", ""))
        term = _term_for_step(name, policy)
        clause = None
        page = None
        rec = primary
        prov = {}
        if term:
            if term in term_meta:
                rec, prov = term_meta[term]
            elif term.split(".", 1)[0] in term_meta:
                rec, prov = term_meta[term.split(".", 1)[0]]
            clause, page = _clause_lookup(prov, term)
        existing = step.get("clause")
        if clause is None and existing and existing != primary.get("source"):
            clause = existing
        if clause is None:
            clause = default_clause
        citation = _cite(rec, clause=clause, page=page)
        step.update({"clause": clause, "citation": citation, "source": citation["source"],
                     "version": citation["version"], "effective_from": citation["effective_from"],
                     "effective_date": citation["effective_date"], "effective_to": citation["effective_to"],
                     "rule_id": citation["rule_id"], "record_id": citation["record_id"]})
        return citation

    step_citations = [cite_step(s) for s in raw.get("steps", [])]

    # Excluded lines keep their reason and gain a citation; a clause named in the reason wins.
    for line in raw.get("lines", []):
        clause, page = None, None
        for reason in line.get("reasons") or []:
            match = re.match(r"Excluded in full:\s*(.+)", str(reason))
            if match:
                clause = match.group(1).strip()
                break
        rec = primary
        if clause is None:
            clause = default_clause
        citation = _cite(rec, clause=clause, page=page)
        line["citation"] = citation
        line["citations"] = [citation] + [dict(c) for c in step_citations if c.get("clause") != citation["clause"]][:1] \
            if len(step_citations) > 1 else [citation]
        line["source"] = citation["source"]
        line["version"] = citation["version"]
        line["effective_from"] = citation["effective_from"]
        line["effective_date"] = citation["effective_date"]
        line["rule_id"] = citation["rule_id"]
        line["record_id"] = citation["record_id"]

    lines = raw.get("lines", [])
    excluded = [
        {"description": l["description"], "category": l["category"], "billed": l["billed"],
         "allowed": l["allowed"], "reasons": list(l["reasons"]), "citation": l["citation"],
         "source": l["source"], "version": l["version"], "effective_date": l["effective_date"]}
        for l in lines if l.get("billed", 0) > 0 and l.get("allowed", 0) == 0
    ]
    return step_citations, excluded


def estimate_bill(bill: dict, policy: dict | None = None, *, registry: RuleRegistry | None = None,
                  market: str = "IN", as_of=None, service_date=None, payer: str | None = None,
                  product: str | None = None, tenant: str | None = None, policy_ref: str | None = None,
                  rule_id: str | None = None, admission_date=None, policy_start=None,
                  history: dict | None = None, room_days: int | None = None,
                  provenance: dict | None = None, root=None, source: str | None = None,
                  version: str | None = None, effective_from=None, effective_to=None) -> dict:
    """Estimate a bill from a registered policy (or an explicitly supplied policy schedule).

    ``as_of`` (or ``service_date``) selects the rule versions in force on that date. Two applicable
    registered policies that disagree produce a conflict result routed to a person.
    """
    code = normalize_market(market)
    day = _iso(service_date or as_of)
    effective_day = day or _now_day()
    admission = _day(admission_date or service_date or as_of)
    ref = policy_ref or rule_id

    candidates: list[dict] = []
    if policy is not None:
        rec = _synthetic_record(policy, market=code, as_of=effective_day, provenance=provenance,
                                rule_id=ref, source=source, version=version,
                                effective_from=effective_from, effective_to=effective_to)
        pol, prov, content, scope = _unpack(rec)
        candidates.append({"record": rec, "policy": pol, "provenance": prov, "content": content, "scope": scope})
    else:
        reg = registry if registry is not None else get_registry(root)
        rules = reg.effective(code, effective_day)
        for rec in rules:
            if ref and ref not in (rec.get("record_id"), rec.get("id")):
                continue
            pol, prov, content, scope = _unpack(rec)
            if not _is_policy_record(rec, pol, content):
                continue
            if not _scope_matches(scope, payer=payer, product=product, tenant=tenant):
                continue
            candidates.append({"record": rec, "policy": pol, "provenance": prov, "content": content, "scope": scope})
        if not candidates:
            if ref:
                raise NoEffectiveRule(f"no effective policy {ref!r} for market {code} on {effective_day}")
            raise NoEffectiveRule(f"no effective policy rules for market {code} on {effective_day}")

    interpretation = _merge_candidates(candidates)
    interpretation["market"] = code
    interpretation["as_of"] = effective_day

    if interpretation["conflicts"]:
        return _conflict_result(interpretation, market=code, as_of=effective_day, bill=bill)

    merged_policy = interpretation["policy"]
    if merged_policy.get("sum_insured") is None:
        raise ValueError("policy needs sum_insured")
    primary_rec = candidates[0]["record"]
    # The deterministic calculator needs source/version on its input; citations above carry the rest.
    calc_policy = copy.deepcopy(merged_policy)
    calc_policy["source"] = primary_rec.get("source") or "unspecified"
    calc_policy["version"] = primary_rec.get("version") or "unspecified"
    if provenance:
        calc_policy["provenance"] = copy.deepcopy(provenance)
    elif interpretation["provenance"]:
        calc_policy["provenance"] = copy.deepcopy(interpretation["provenance"])

    start_day = _day(policy_start or merged_policy.get("policy_start"))
    raw = apply_rules(bill, calc_policy, admission_date=admission, policy_start=start_day, history=history,
                      room_days=room_days)
    step_citations, excluded = _enrich_result(raw, interpretation, merged_policy, market=code, as_of=effective_day)
    raw["excluded_lines"] = excluded
    raw["clauses"] = {s["step"]: s.get("clause") for s in raw.get("steps", [])}

    eligibility = _eligibility(merged_policy, interpretation, service_day=_day(day) or admission,
                               admission_day=admission, policy_start=start_day,
                               items=list(bill.get("items", [])), history=history)
    sources = interpretation["sources"]
    primary_citation = _cite(primary_rec)
    auth = {
        "status": "not_authorised", "authorised": False, "requires_human": True,
        "blocked_by_conflict": False,
        "detail": "payment authorisation is a separate insurer/TPA decision; this engine only estimates benefits",
        "citations": [],
    }
    interp = {
        "status": "done", "market": code, "as_of": effective_day, "terms": interpretation["terms"],
        "sources": sources, "rules": [
            {"record_id": r.get("record_id"), "id": r.get("id"), "version": r.get("version"),
             "source": r.get("source"), "effective_from": r.get("effective_from"),
             "effective_to": r.get("effective_to"), "licence": r.get("licence"),
             "title": r.get("title")}
            for r in interpretation["rules"]],
        "conflicts": [], "fallback": False,
    }
    status = "estimated" if eligibility["eligible"] else "ineligible"
    policy_meta = {
        "source": primary_rec.get("source") or merged_policy.get("source") or "unspecified",
        "version": primary_rec.get("version") or merged_policy.get("version") or "unspecified",
        "rule_id": primary_rec.get("id"), "record_id": primary_rec.get("record_id"),
        "effective_from": primary_rec.get("effective_from"), "effective_to": primary_rec.get("effective_to"),
        "effective_date": primary_rec.get("effective_from"),
        "registered": len(interpretation["rules"]) > 0 and not str(primary_rec.get("record_id", "")).startswith("inline:"),
        "sources": sources,
    }
    benefit = {
        "status": "done" if eligibility["eligible"] or raw.get("totals") else "done",
        "totals": raw.get("totals"), "lines": raw.get("lines", []), "steps": raw.get("steps", []),
        "excluded_lines": excluded, "warnings": list(raw.get("warnings", [])),
        "citations": step_citations or [primary_citation],
        "citation": primary_citation,
    }
    out = dict(raw)
    out.update({
        "estimate": True, "label": "estimate", "status": status, "state": status,
        "conflict": False, "requires_human": not eligibility["eligible"] and eligibility["status"] == "restricted",
        "human_queue": None if eligibility["eligible"] else ("eligibility_review" if not eligibility["eligible"] else None),
        "policy": policy_meta, "sources": sources, "citations": step_citations + eligibility["citations"] + [primary_citation],
        "terms": interpretation["terms"],
        "stages": {"policy_interpretation": interp, "eligibility": eligibility,
                   "benefit_calculation": benefit, "payment_authorisation": auth},
        "policy_interpretation": interp, "eligibility": eligibility,
        "benefit_calculation": benefit, "payment_authorisation": auth,
        "disclaimer": calc.ADVICE,
        "rounding": dict(calc_rounding()),
    })
    if out.get("inputs") is None:
        out["inputs"] = {
            "bill_items": copy.deepcopy(bill.get("items", [])), "tax": bill.get("tax"), "room_days": room_days,
            "policy": {k: copy.deepcopy(merged_policy.get(k)) for k in merged_policy},
            "market": code, "as_of": effective_day, "admission_date": admission.isoformat() if admission else None,
            "policy_start": start_day.isoformat() if start_day else None,
        }
    else:
        out["inputs"]["policy"] = {k: copy.deepcopy(merged_policy.get(k)) for k in merged_policy}
        out["inputs"]["market"] = code
        out["inputs"]["as_of"] = effective_day
    return out


# Aliases kept short for callers that import from codingict.policies.
estimate = estimate_bill
evaluate = estimate_bill
payer_policy_estimate = estimate_bill


class PayerPolicyEngine:
    """Thin object wrapper around estimate_bill with a bound registry and default market."""

    def __init__(self, registry: RuleRegistry | None = None, market: str = "IN", root=None):
        self.registry = registry if registry is not None else get_registry(root)
        self.market = market

    def estimate(self, bill: dict, **kwargs) -> dict:
        kwargs.setdefault("registry", self.registry)
        kwargs.setdefault("market", self.market)
        return estimate_bill(bill, **kwargs)

    def resolve(self, as_of=None, *, market: str | None = None, payer: str | None = None,
                product: str | None = None, tenant: str | None = None, rule_ref: str | None = None) -> dict:
        code = normalize_market(market or self.market)
        day = _iso(as_of) or _now_day()
        rules = []
        for rec in self.registry.effective(code, day):
            if rule_ref and rule_ref not in (rec.get("record_id"), rec.get("id")):
                continue
            pol, prov, content, scope = _unpack(rec)
            if not _is_policy_record(rec, pol, content):
                continue
            if not _scope_matches(scope, payer=payer, product=product, tenant=tenant):
                continue
            rules.append(rec)
        if not rules and rule_ref:
            raise NoEffectiveRule(f"no effective policy {rule_ref!r} for market {code} on {day}")
        interp = _merge_candidates([{"record": r, **_dict_of(r)} for r in rules])
        return {"market": code, "as_of": day, "fallback": False, "rules": rules,
                "terms": interp["terms"], "conflicts": interp["conflicts"], "sources": interp["sources"]}


def _dict_of(rec: dict) -> dict:
    pol, prov, content, scope = _unpack(rec)
    return {"record": rec, "policy": pol, "provenance": prov, "content": content, "scope": scope}


PolicyEngine = PayerPolicyEngine


def publish_schedule(registry: RuleRegistry, policy: dict, *, rule_id: str, market: str, author: str,
                     reviewer: str, approver: str, source: str | None = None,
                     licence: str = "internal-reviewed", effective_from=None, effective_to=None,
                     title: str | None = None, payer: str | None = None, product: str | None = None,
                     tenant: str | None = None, provenance: dict | None = None, version: str | None = None) -> dict:
    """Create, independently review, approve and publish a policy schedule rule in one helper call."""
    content: dict = {"policy": copy.deepcopy(policy),
                     "provenance": copy.deepcopy(provenance or policy.get("provenance") or {})}
    if payer:
        content["payer"] = payer
    if product:
        content["product"] = product
    if tenant:
        content["tenant"] = tenant
    rule = {
        "id": rule_id, "market": market, "kind": "policy_schedule",
        "title": title or policy.get("source") or rule_id,
        "source": source or policy.get("source") or rule_id,
        "licence": licence, "effective_from": effective_from or _now_day(),
        "effective_to": effective_to, "content": content,
    }
    draft = registry.create_draft(rule, author, version=version)
    registry.submit_review(draft["record_id"], reviewer)
    registry.approve(draft["record_id"], approver)
    return registry.publish(draft["record_id"])


def schedule_rule(policy: dict, *, rule_id: str, market: str, source: str | None = None,
                  licence: str = "internal-reviewed", effective_from=None, effective_to=None,
                  title: str | None = None, payer: str | None = None, product: str | None = None,
                  tenant: str | None = None, provenance: dict | None = None) -> dict:
    """Build the rule dict accepted by RuleRegistry.create_draft for a schedule policy."""
    content: dict = {"policy": copy.deepcopy(policy),
                     "provenance": copy.deepcopy(provenance or policy.get("provenance") or {})}
    for key, value in (("payer", payer), ("product", product), ("tenant", tenant)):
        if value:
            content[key] = value
    return {
        "id": rule_id, "market": market, "kind": "policy_schedule",
        "title": title or policy.get("source") or rule_id,
        "source": source or policy.get("source") or rule_id,
        "licence": licence, "effective_from": effective_from or _now_day(),
        "effective_to": effective_to, "content": content,
    }
