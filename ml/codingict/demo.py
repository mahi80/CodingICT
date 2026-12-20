"""Showcase: a fixed set of synthetic cases that tells the product story the same way every time.

seed() runs every case through the live flow again and writes a manifest of the new encounter ids. Nothing is deleted:
earlier encounters stay in the workspace and its audit log, the showcase simply points at the fresh ones. Each case
records what it was expected to show and what actually happened, so a presenter sees at once if the model changed.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "data" / "demo" / "showcase" / "cases.json"
ACTOR = "showcase@codingict.demo"


CLAIM_MARKET = {"us-paid": "US", "us-denied": "US", "us-claims": "US", "india-cashless": "IN"}    # showcase claim -> market


class _OtherMarket(Exception):
    """The workspace has chosen a market this claim does not belong to."""


def _markets(ws) -> set[str]:
    """The markets this workspace handles: both when none was chosen."""
    from . import market
    m = market.get(ws.root)["market"]
    return {"US", "IN"} if m == "ALL" else {m}


def _manifest(ws) -> Path:
    return ws.root / "showcase.json"


def load(ws) -> dict | None:
    p = _manifest(ws)
    if not p.exists():
        return None
    m = json.loads(p.read_text())
    for c in m["cases"]:                       # live status, so the page reflects what the presenter has done since
        v = ws.view(c["encounter_id"]) if c.get("encounter_id") else None
        c["status"] = (v or {}).get("status")
    if m.get("claims"):                        # a claim made before the market was chosen is not shown for the other one
        markets = _markets(ws)
        m["claims"] = [c for c in m["claims"] if CLAIM_MARKET.get(c.get("key"), next(iter(markets))) in markets]
    return m


SHOWCASE_FLOW = "showcase-coding"


def showcase_flow(ws, flow_id: str = "autonomous-coding") -> str:
    """The flow the showcase runs through. A workspace saved before the LLM second-opinion gate existed keeps an
    'autonomous-coding' flow with no LLM step, and the router then sends every claim to a person. In that case the
    showcase uses a copy of today's default flow (saved as 'showcase-coding'); the user's own flow is left untouched."""
    from .flow import default_flows
    try:
        f = ws.get_flow(flow_id)
    except FileNotFoundError:
        f = None
    if f and any(n.get("type") == "llm.review" for n in f.get("nodes", [])):
        return flow_id
    base = next(x for x in default_flows((f or {}).get("settings", {}).get("model", "champion")) if x["id"] == "autonomous-coding")
    ws.save_flow({**base, "id": SHOWCASE_FLOW, "name": "Showcase: autonomous coding with LLM second opinion",
                  "description": base["description"] + " Copy used by the Showcase page."})
    return SHOWCASE_FLOW


def seed(ws, flow_id: str = "autonomous-coding") -> dict:
    from . import e2e
    flow_id = showcase_flow(ws, flow_id)
    spec = json.loads(CASES.read_text())
    dos = spec["date_of_service"]
    out = []
    for case in spec["cases"]:
        rec = {k: case[k] for k in ("key", "title", "story", "expect", "source_id")}
        if case["expect"] == "e2e":
            b = spec["bill"]
            if _markets(ws) == {"US"}:
                # The hospital bill and the payable estimate are the India desk's: a US-only workspace shows the note
                # becoming a finished claim, and says so.
                rec.update(title="Note to finished claim, end to end",
                           story="One end-to-end run: the note is coded straight through and becomes a finished claim, "
                                 "each code with the words that support it. (The hospital-bill estimate is the India "
                                 "desk's and is shown in the India market.)")
                r = e2e.run(ws, case["text"], flow_id, ACTOR, None, dos, market="US")
            else:
                r = e2e.run(ws, case["text"], flow_id, ACTOR, None, dos, bill_text=(ROOT / b["bill_file"]).read_text(),
                            policy_id=b["policy_id"])
            rec.update(encounter_id=r["encounter_id"], got="e2e complete" if r["stage"] == "complete" else "e2e stopped at a coder",
                       ok=r["stage"] == "complete", payable=(r.get("estimate") or {}).get("totals", {}).get("payable"))
        else:
            sub = ws.submit(case["text"], flow_id, None, ACTOR, None, dos)
            eid = sub["encounter_id"]
            from .case_registry import attach_encounter
            attach_encounter(ws, eid, ACTOR, None, dos)
            status = (ws.view(eid) or {}).get("status")
            rec["encounter_id"] = eid
            if case["expect"] == "auto":
                rec.update(got=status, ok=status == "finalized")
            elif case["expect"] == "review":
                rec.update(got=status, ok=status == "pending_review")
            elif case["expect"] == "query":
                if status == "pending_review":
                    ws.review(eid, "reject", note=spec["query"]["question"], reviewer=ACTOR)
                    status = (ws.view(eid) or {}).get("status")
                rec.update(got=status, ok=status == "query_sent", reply=spec["query"]["reply"])
        if not rec["ok"] and rec.get("encounter_id"):
            rec["why"] = why_a_coder(ws, rec["encounter_id"])
        out.append(rec)
    claims = seed_claims(ws, out, spec, (load(ws) or {}).get("claims") or [])
    m = {"created": time.time(), "date_of_service": dos, "synthetic": True, "cases": out, "claims": claims,
         "all_as_expected": all(c["ok"] for c in out) and all(c["ok"] for c in claims)}
    _manifest(ws).write_text(json.dumps(m, indent=1))
    return load(ws)


def seed_claims(ws, cases: list[dict], spec: dict, before: list[dict] | None = None) -> list[dict]:
    """After coding, show what happens to the claim: a US claim paid, a US claim denied and worked, and an Indian
    cashless claim from pre-authorisation to the payment instruction. All synthetic, through the labelled sandbox.
    Claims are never deleted (they carry an audit trail): a claim from the last reset that is still in the state the
    story starts from is shown again, so pressing Reset does not pile up copies; one that was worked is replaced."""
    out = []
    markets = _markets(ws)
    wanted = [k for k in ("us-paid", "us-denied", "india-cashless") if CLAIM_MARKET[k] in markets]
    prev = {c["key"]: c for c in (before or []) if c.get("ok") and c.get("claim_id") and c["key"] in wanted}
    try:
        from .rcm.claims import UsClaims
        from .tpa import Claims
        us0, tpa0 = UsClaims(ws.root / "us_claims.sqlite"), Claims(ws.root / "tpa.sqlite")
        for key, c in list(prev.items()):
            try:
                now = (tpa0 if key.startswith("india") else us0).get(c["claim_id"])
            except Exception:
                now = None
            if not now or now.get("state") != c["state"]:
                prev.pop(key)
    except Exception:
        prev = {}
    if len(prev) == len(wanted):
        return [prev[k] for k in wanted]

    def add(key, title, story, link, state, ok, **extra):
        out.append({"key": key, "title": title, "story": story, "link": link, "state": state, "ok": ok, **extra})

    def case_for(source: str, cid: str, **kw) -> str | None:
        """Link a showcase claim to its case the way the claim endpoints do. Never blocks the showcase."""
        try:
            from .case_registry import CaseRegistry
            reg = CaseRegistry(ws.root / "case_registry.sqlite", getattr(ws, "tenant", None) or "default")
            return reg.attach(ACTOR, source, cid, **kw)["case_id"]
        except Exception:  # noqa: BLE001
            return None

    auto = next((c for c in cases if c["expect"] == "auto" and c.get("ok")), None)
    try:
        if "US" not in markets:
            raise _OtherMarket
        from .rcm.adapters import SandboxAdapter
        from .rcm.claims import UsClaims
        from .rcm_api import SYNTHETIC
        us = UsClaims(ws.root / "us_claims.sqlite")
        how = "The auto-coded encounter"
        if not auto:  # e.g. the LLM second opinion disagreed or is not configured: a coder approves one first
            auto = next((c for c in cases if c["expect"] == "auto" and c.get("got") == "pending_review"), None)
            if auto:
                ws.review(auto["encounter_id"], "approve", reviewer="showcase-coder@demo")
                how = "The encounter, once a coder approved it,"
        enc = ((ws.view(auto["encounter_id"]) or {}).get("claim") if auto else None)
        if not enc:
            raise ValueError("no finalized encounter to bill")
        base = {k: v for k, v in SYNTHETIC.items()} | {"service_date": spec["date_of_service"]
                                                        if spec["date_of_service"] <= time.strftime("%Y-%m-%d")
                                                        else time.strftime("%Y-%m-%d")}
        for key, scen, title, story, want in (
                ("us-paid", "paid", "US claim: coded, sent, paid",
                 f"{how} becomes a complete 837P, goes to the clearinghouse sandbox, and the 999, 277CA "
                 "and 835 come back. The payer paid it with a fee-schedule write-off and a co-payment.", "paid"),
                ("us-denied", "denied_necessity", "US claim: denied, then worked",
                 "The same kind of claim denied as not medically necessary (CO-50). Draft the appeal from the chart "
                 "evidence, or send a corrected claim.", "denied")):
            c = us.create(ACTOR, {**base, "sandbox_scenario": scen}, {**enc, "encounter_id": auto["encounter_id"]},
                          masters=False)   # fictional payer and provider: not checked against a customer's masters
            us.submit(c["id"], ACTOR)
            us.dispatch(SandboxAdapter(us))
            c = us.get(c["id"])
            bp = c.get("billing_provider") or {}
            case_id = case_for("us_claim", c["id"], via=("encounter", auto["encounter_id"]), market="US",
                               payer=(c.get("payer") or {}).get("name") or "unknown",
                               product=(c.get("payer") or {}).get("payer_id") or "unknown",
                               service_date=c["service_date"], setting="outpatient",
                               organisation={"id": "npi-" + str(bp.get("npi") or "unknown"), "kind": "other",
                                             "name": bp.get("name") or None},
                               metadata={"organisation_verified": False, "synthetic": True})
            add(key, title, story, "/rcm", c["state"], c["state"] == want, claim_id=c["id"],
                pcn=c["patient_control_number"], case_id=case_id)
    except _OtherMarket:
        pass
    except Exception as e:  # the coding showcase must still load if a claim step fails
        add("us-claims", "US claims", "Could not prepare the US claims.", "/rcm", "error", False, error=str(e)[:200])
    try:
        if "IN" not in markets:
            raise _OtherMarket
        from .e2e import load_policy
        from .tpa import Claims
        tpa = Claims(ws.root / "tpa.sqlite")
        b = spec["bill"]
        hosp = "Demo Hospital (fictional)"
        k = tpa.request(f"hospital:{hosp.lower()}", "Showcase Patient", hosp, load_policy(b["policy_id"]), b["policy_id"],
                        "type 2 diabetes with hypertension, inpatient control", 40000.0, 3)
        k = tpa.approve(k["id"], "showcase-desk@demo", 40000.0, "showcase")
        k = tpa.discharge(k["id"], f"hospital:{hosp.lower()}", (ROOT / b["bill_file"]).read_text(), 3)
        for d in k["documents"]["missing"]:
            k = tpa.add_document(k["id"], f"hospital:{hosp.lower()}", d, f"{d} (synthetic)")
        k = tpa.settle(k["id"], "showcase-desk@demo", k["proposed_settlement"])
        k = tpa.instruct_payment(k["id"], "showcase-finance@demo", 10.0)
        from .case_registry import hospital_ref
        india_case = case_for("tpa_claim", k["id"], market="IN", payer="demo policy (fictional)", product=b["policy_id"],
                              service_date=time.strftime("%Y-%m-%d"), setting="inpatient",
                              organisation=hospital_ref(hosp), metadata={"organisation_verified": False, "synthetic": True})
        add("india-cashless", "India cashless claim: pre-auth to payment",
            "Pre-authorisation approved inside the 1-hour limit, final bill read and checked, deductions applied with "
            "their clauses, claim file complete, settled by the desk, and a payment instruction sent by finance. Confirm "
            "it with a bank reference, or paste a bank statement to match it.", "/tpa", k["state"],
            k["state"] == "payment_instructed", claim_id=k["id"], settled=k["settled_amount"], case_id=india_case)
    except _OtherMarket:
        pass
    except Exception as e:
        add("india-cashless", "India cashless claim", "Could not prepare the cashless claim.", "/tpa", "error", False, error=str(e)[:200])
    return out


def why_a_coder(ws, eid: str) -> dict:
    """When a case the story expects to go straight through stops at a coder, say why in plain words. With a live AI
    second opinion this happens: its answers vary run to run, and an objection no cited rule settles must go to a
    person. That is the safety design working, so the showcase explains it rather than calling it an error."""
    v = ws.view(eid) or {}
    r = v.get("result") or {}
    llm = r.get("llm") or {}
    ver = llm.get("verification") or {}
    settled = [f"{o['code']} ({o['rule']})" for o in ver.get("objections") or [] if o.get("outcome") == "rejected"]
    standing = list(ver.get("standing") or [])
    if llm.get("error"):
        return {"kind": "llm_unavailable", "text": "The AI second opinion was unavailable, so a coder decides."}
    if standing:
        return {"kind": "llm_objection", "standing": standing, "settled": settled,
                "text": "The AI second opinion raised " + ", ".join(standing) + ", which no cited rule settles, so a "
                        "coder decides." + (f" Settled by rules: {', '.join(settled)}." if settled else "")}
    reasons = [x for x in r.get("reasons") or [] if not str(x).startswith(("LLM", "Independent check"))]
    return {"kind": "other", "text": (reasons[0] if reasons else f"It stopped at {v.get('status')}.")[:300]}
