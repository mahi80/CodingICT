"""Intelligence dashboard (plan Phase 8 and 15): one read-only view of how the platform is doing in this workspace.

Every section says where its figures come from. Each is computed on its own, so one failing source shows an error
for that section only. Nothing here is a validated accuracy claim: these are this workspace's own records, which
on the demo are synthetic. A measure with no source yet says so instead of showing a number.
"""
from __future__ import annotations

import datetime as dt
import json
import time
from collections import Counter

NOTE = ("This workspace's own records (synthetic on the demo). Not a validated accuracy, denial or revenue claim; "
        "those need the independent study in docs/CLINICAL_VALIDATION_PROGRAM.md.")


def _pct(a: float, b: float) -> float | None:
    return round(100.0 * a / b, 1) if b else None


def _section(fn, *a) -> dict:
    try:
        return fn(*a)
    except Exception as e:  # noqa: BLE001 - one source failing must not blank the dashboard
        return {"error": f"{type(e).__name__}: could not be computed"}


def automation(ws) -> dict:
    rows = ws.encounters(limit=100_000)
    status = Counter(r.get("status") for r in rows)
    decisions = Counter(r.get("decision") for r in rows if r.get("status") == "finalized")
    done = sum(decisions.values())
    routed = len(rows)
    return {"source": "encounter index", "encounters": routed, "by_status": dict(status),
            "finalized": done, "auto_finalized": decisions.get("auto", 0),
            "automation_rate_pct": _pct(decisions.get("auto", 0), done),
            "waiting_for_coder": status.get("pending_review", 0),
            "provider_queries_open": status.get("query_sent", 0),
            "human_touch_rate_pct": _pct(routed - decisions.get("auto", 0), routed)}


def quality(ws) -> dict:
    from .assurance.report import report as assurance_report
    from .qa import QA
    qa = QA(ws.root).report()
    fb = []
    if ws.feedback_path.exists():
        fb = [json.loads(x) for x in ws.feedback_path.read_text().splitlines() if x.strip()]
    reviewed = [r for r in fb if r.get("action") in ("approve", "edit")]
    corrected = [r for r in reviewed if r.get("action") == "edit" and (r.get("changed") or r.get("em_changed"))]
    a = assurance_report(ws.root)
    return {"source": "blind QA audits, coder reviews, Intelligence Assurance",
            "qa_audited": qa.get("audited"), "qa_lanes": qa.get("lanes"),
            "coder_reviews": len(reviewed), "coder_corrections": len(corrected),
            "correction_rate_pct": _pct(len(corrected), len(reviewed)),
            "assurance_week": a["week"], "assurance_checked": a["reverified"],
            "assurance_hard_rate_pct": None if a["hard_rate"] is None else round(100 * a["hard_rate"], 1),
            "llm_disagreement_pct": None if a["llm_disagreement_rate"] is None else round(100 * a["llm_disagreement_rate"], 1),
            "families_paused": sorted((a["controls"].get("families") or {}).keys()),
            "workspace_paused": bool(a["controls"].get("all")),
            # Where the assurance log lives, and whether the database keeps the application out of it (checked on
            # the server). A file log is tamper-evident only.
            "assurance_store": a["store"]["mode"], "assurance_store_separated": a["store"]["separated"]}


def documentation(ws) -> dict:
    asked = answered = 0
    for r in ws.encounters(limit=100_000):
        kinds = {e["event_type"] for e in ws.audit(r["encounter_id"])}
        asked += "ProviderQueryRequested" in kinds
        answered += "ProviderQueryAnswered" in kinds
    return {"source": "encounter event logs", "provider_queries_sent": asked, "answered": answered,
            "answer_rate_pct": _pct(answered, asked)}


def us_claims(ws) -> dict:
    from .db import database_url
    from .rcm.claims import UsClaims
    p = ws.root / "us_claims.sqlite"
    if not database_url() and not p.exists():       # on PostgreSQL the claims are in the database, not in this file
        return {"source": "US claims", "claims": 0}
    us = UsClaims(p)
    m = us.metrics()
    rows = us.list()
    appealed = sum(1 for c in rows if c.get("state") == "appealed")
    return {"source": "US claims (clearinghouse sandbox on the demo)",
            **{k: m.get(k) for k in ("claims", "submitted", "clean_claim_rate_pct", "denial_rate_pct", "collection_pct",
                                     "days_to_payment_median", "open_ar_by_age", "denied_amount_by_category",
                                     "timely_filing_at_risk")},
            "first_pass_acceptance_pct": m.get("clean_claim_rate_pct"),
            "appeals_open": appealed,
            "appeal_success_pct": None,
            "appeal_success_note": "US appeal outcomes are not recorded yet (an 835 after an appeal is not linked to it)"}


def india_claims(ws) -> dict:
    from .tpa import Claims
    from .tpa.metrics import compute
    from .db import database_url
    p = ws.root / "tpa.sqlite"
    if not database_url() and not p.exists():       # on PostgreSQL the claims are in the database, not in this file
        return {"source": "India TPA desk", "claims": 0}
    m = compute(Claims(p))
    return {"source": "India TPA desk", **m}


def model(ws) -> dict:
    from . import releases
    s = releases.status(ws)
    rep_path = ws.model_dir(s["live"]) / "report.json"
    rep = json.loads(rep_path.read_text()) if rep_path.exists() else {}
    routing = rep.get("routing") or {}
    return {"source": "release ledger and the live model's evaluation report (synthetic test split)",
            "live": s["live"], "fingerprint": (s["live_fingerprint"] or "")[:12], "promotion": s["mode"],
            "waiting_for_approval": [p["model"] for p in s["pending"]],
            "claim_accuracy_synthetic": rep.get("pipeline_claim_accuracy"),
            "automation_rate_at_target_synthetic": routing.get("automation_rate"),
            "auto_accuracy_synthetic": routing.get("auto_accuracy"),
            "releases": len(s["history"])}


def sources(ws) -> dict:
    from . import codeset, market
    from .policies.registry import RuleRegistry
    from .retrieval.cubes import CUBES
    today = dt.date.today()
    need = codeset.edition_for(today)
    loaded = codeset.available()
    cubes = [{"cube": c.name, "owner": c.owner, "version": c.version, "effective_to": c.effective_to,
              "stale": bool(c.effective_to and c.effective_to < today.isoformat())} for c in CUBES.values()]
    reg = RuleRegistry(ws.root / "rule_registry.json").status()
    m = market.get(ws.root)["market"]
    from . import customer_config
    setup = customer_config.export(ws.root)
    return {"source": "reference data, retrieval cubes, policy registry, customer setup",
            "customer_setup": setup["counts"], "customer_setup_fingerprint": setup["fingerprint"],
            # Which store holds encounters, events and paused reviews. Only its kind: no address, no credentials.
            "database": getattr(getattr(ws, "conn", None), "kind", None),
            "icd10cm_editions_loaded": [f"FY{y}" for y in loaded], "icd10cm_edition_today": f"FY{need}",
            "icd10cm_today_loaded": need in loaded,
            "next_edition_loaded": (need + 1) in loaded,
            "retrieval_cubes": cubes, "stale_cubes": [c["cube"] for c in cubes if c["stale"]],
            "policy_rules": reg["records"], "policy_rules_by_market": reg["by_market"],
            "market": m}


def alerts(ws) -> dict:
    from . import ops_alerts
    st = ops_alerts.state(ws.root).values()
    open_ = [a for a in st if a["open"]]
    return {"source": "operational alerts", "open": len(open_),
            "critical_open": sum(a["severity"] == "critical" for a in open_),
            "open_keys": sorted(a["key"] for a in open_)}


def compute(ws) -> dict:
    return {"generated_at": time.time(), "note": NOTE,
            "automation": _section(automation, ws), "quality": _section(quality, ws),
            "documentation": _section(documentation, ws), "us_claims": _section(us_claims, ws),
            "india_claims": _section(india_claims, ws), "model": _section(model, ws),
            "sources": _section(sources, ws), "alerts": _section(alerts, ws),
            "revenue_opportunities": {"source": "not built",
                                      "note": "Missed-charge and underpayment detection are designed in "
                                              "docs/REVENUE_INTELLIGENCE_DESIGN.md (M8) and need contract and "
                                              "remittance history; no figure is shown until then."}}
