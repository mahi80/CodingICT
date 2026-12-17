"""A cashless claim from pre-authorisation to settlement, as a TPA desk runs it.

  requested --approve--> approved --enhance--> enhancement_requested --approve--> approved
      |                     |                                                         |
      +--query/deny         +--discharge (final bill) --> discharged --settle--> settled
                                                              |--query (back to the hospital)

The system prepares every figure: at discharge it reads the final bill, runs the arithmetic checks and risk indicators,
applies the policy, and proposes a settlement capped by the approved amount and the remaining sum insured. Money is only
ever approved or settled by a person, and never by the person who raised the request. Every step is an event with
actor, time, amount and note.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from . import clocks as _clocks
from .eligibility import check as _eligibility
from . import documents as _docs

OPEN = {"requested", "approved", "enhancement_requested", "discharged", "query"}


class ClaimError(ValueError):
    pass


def _r(x: float) -> float:
    return round(float(x), 2)


class Claims:
    def __init__(self, path: Path):
        self.lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
        self.db.execute("""CREATE TABLE IF NOT EXISTS tpa_claims (id TEXT PRIMARY KEY, created REAL, state TEXT, body TEXT)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS tpa_events (id TEXT PRIMARY KEY, claim TEXT, at REAL, kind TEXT,
                           actor TEXT, body TEXT)""")
        self.db.commit()

    # ------------------------------------------------------------------ storage
    DERIVED = ("events", "clocks", "clock", "documents", "letter")

    def _save(self, c: dict) -> None:
        c = {k: v for k, v in c.items() if k not in self.DERIVED}
        self.db.execute("INSERT INTO tpa_claims VALUES (?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state, body=excluded.body",
                        (c["id"], c["created"], c["state"], json.dumps(c)))

    def _event(self, cid: str, kind: str, actor: str | None, body: dict) -> None:
        self.db.execute("INSERT INTO tpa_events VALUES (?,?,?,?,?,?)",
                        (f"te-{uuid.uuid4().hex[:12]}", cid, self.now(), kind, actor, json.dumps(body, default=str)))

    def get(self, cid: str) -> dict:
        r = self.db.execute("SELECT body FROM tpa_claims WHERE id=?", (cid,)).fetchone()
        if not r:
            raise LookupError(f"no claim {cid}")
        c = json.loads(r[0])
        c["events"] = [{"at": e[0], "kind": e[1], "actor": e[2], **json.loads(e[3])} for e in
                       self.db.execute("SELECT at, kind, actor, body FROM tpa_events WHERE claim=? ORDER BY at", (cid,)).fetchall()]
        c["documents"] = _docs.checklist(c.get("route", "cashless"), c.get("received_docs") or {}, bool(c.get("accident")))
        c["clocks"] = _clocks.clocks(c["events"], self.now())
        c["clock"] = _clocks.current(c["clocks"])
        return c

    def now(self) -> float:
        return time.time()

    def _events(self, cid: str) -> list[dict]:
        return [{"at": a, "kind": k} for a, k in
                self.db.execute("SELECT at, kind FROM tpa_events WHERE claim=? ORDER BY at", (cid,)).fetchall()]

    def timeliness(self) -> dict:
        ids = [r[0] for r in self.db.execute("SELECT id FROM tpa_claims").fetchall()]
        return _clocks.summary([_clocks.clocks(self._events(i), self.now()) for i in ids])

    def list(self, state: str | None = None) -> list[dict]:
        q = "SELECT body FROM tpa_claims" + (" WHERE state=?" if state else "") + " ORDER BY created DESC LIMIT 200"
        out = []
        for (b,) in self.db.execute(q, (state,) if state else ()).fetchall():
            c = json.loads(b)
            out.append({k: c.get(k) for k in ("id", "created", "state", "route", "patient", "hospital", "policy_id", "approved_total",
                                               "estimate", "proposed_settlement", "settled_amount")})
            out[-1]["clock"] = _clocks.current(_clocks.clocks(self._events(c["id"]), self.now()))
            out[-1]["waiting_period_blocking"] = bool((c.get("eligibility") or {}).get("blocking"))
        return out

    # ------------------------------------------------------------------ steps
    def request(self, actor: str, patient: str, hospital: str, policy: dict, policy_id: str, diagnosis: str,
                estimate: float, planned_days: int | None = None, encounter_id: str | None = None, policy_start: str | None = None,
                admission_date: str | None = None, declared: list[str] | None = None) -> dict:
        if estimate <= 0:
            raise ClaimError("the pre-authorisation estimate must be more than zero")
        si = float(policy.get("sum_insured") or 0) - float(policy.get("used_sum_insured") or 0)
        c = {"id": f"tpa-{uuid.uuid4().hex[:10]}", "created": time.time(), "state": "requested", "patient": patient,
             "hospital": hospital, "policy_id": policy_id, "policy": policy, "diagnosis": diagnosis, "encounter_id": encounter_id,
             "estimate": _r(estimate), "planned_days": planned_days, "requested_by": actor, "approved_total": 0.0,
             "sum_insured_left": _r(si), "notes": [], "policy_start": policy_start or policy.get("policy_start"),
             "admission_date": admission_date,
             "eligibility": _eligibility(policy, diagnosis, policy_start, admission_date, declared)}
        if estimate > si:
            c["notes"].append(f"Estimate {estimate:,.2f} is above the sum insured left ({si:,.2f}); at most {si:,.2f} can be approved.")
        with self.lock:
            self._save(c)
            self._event(c["id"], "PreauthRequested", actor, {"estimate": c["estimate"], "diagnosis": diagnosis})
            self.db.commit()
        return self.get(c["id"])

    def reimburse(self, actor: str, patient: str, hospital: str, policy: dict, policy_id: str, diagnosis: str, bill_text: str,
                  room_days: int | None = None, policy_start: str | None = None, admission_date: str | None = None,
                  declared: list[str] | None = None, accident: bool = False) -> dict:
        """A claim the patient files after paying the hospital: no pre-auth, no approved amount, no IRDAI hour clock.
        It is assessed straight from the bills, capped by the sum insured left, and needs the reimbursement checklist."""
        si = float(policy.get("sum_insured") or 0) - float(policy.get("used_sum_insured") or 0)
        c = {"id": f"tpa-{uuid.uuid4().hex[:10]}", "created": self.now(), "state": "submitted", "route": "reimbursement",
             "patient": patient, "hospital": hospital, "policy_id": policy_id, "policy": policy, "diagnosis": diagnosis,
             "encounter_id": None, "estimate": 0.0, "planned_days": room_days, "requested_by": actor, "approved_total": 0.0,
             "sum_insured_left": _r(si), "notes": [], "policy_start": policy_start or policy.get("policy_start"),
             "admission_date": admission_date, "accident": accident,
             "eligibility": _eligibility(policy, diagnosis, policy_start, admission_date, declared)}
        with self.lock:
            self._save(c)
            self.db.commit()
        try:
            return self._assess(c, actor, bill_text, room_days, "ReimbursementSubmitted")
        except ClaimError:
            with self.lock:
                self.db.execute("DELETE FROM tpa_claims WHERE id=?", (c["id"],)); self.db.commit()
            raise

    def _approver(self, c: dict, actor: str | None, raised_by: str | None) -> None:
        if not actor:
            raise ClaimError("an approval needs a named person")
        if raised_by and actor.lower() == raised_by.lower():
            raise ClaimError("the person who raised a request cannot approve it")

    def approve(self, cid: str, actor: str, amount: float, note: str = "") -> dict:
        c = self.get(cid)
        if c["state"] not in ("requested", "enhancement_requested", "query"):
            raise ClaimError(f"nothing to approve: the claim is {c['state']}")
        if c.get("route") == "reimbursement":
            raise ClaimError("a reimbursement claim is settled from its bills, not approved in advance")
        self._approver(c, actor, c.get("enhancement_by") if c["state"] == "enhancement_requested" else c["requested_by"])
        if amount <= 0:
            raise ClaimError("the approved amount must be more than zero")
        if amount > c["sum_insured_left"] + 0.005:
            raise ClaimError(f"{amount:,.2f} is above the sum insured left ({c['sum_insured_left']:,.2f})")
        if (c.get("eligibility") or {}).get("blocking") and c["state"] in ("requested", "query") and not note.strip():
            raise ClaimError("a waiting period is not served for this diagnosis: deny citing the clause, "
                             "or write why you are approving anyway")
        kind = "EnhancementApproved" if c["state"] == "enhancement_requested" else "PreauthApproved"
        c.update(state="approved", approved_total=_r(amount))
        with self.lock:
            self._save(c); self._event(cid, kind, actor, {"approved_total": c["approved_total"], "note": note}); self.db.commit()
        return self.get(cid)

    def enhance(self, cid: str, actor: str, new_estimate: float, reason: str) -> dict:
        c = self.get(cid)
        if c["state"] != "approved":
            raise ClaimError("an enhancement can only follow an approval")
        if new_estimate <= c["approved_total"]:
            raise ClaimError("the new estimate must be above the amount already approved")
        if not reason.strip():
            raise ClaimError("say why more is needed (for example, a longer stay or a change of procedure)")
        c.update(state="enhancement_requested", estimate=_r(new_estimate), enhancement_by=actor)
        with self.lock:
            self._save(c); self._event(cid, "EnhancementRequested", actor, {"estimate": c["estimate"], "reason": reason}); self.db.commit()
        return self.get(cid)

    def query(self, cid: str, actor: str, question: str) -> dict:
        c = self.get(cid)
        if c["state"] not in ("requested", "enhancement_requested", "discharged"):
            raise ClaimError(f"no open step to query: the claim is {c['state']}")
        if not question.strip():
            raise ClaimError("write the question for the hospital")
        c.update(state="query", query_from=c["state"])
        with self.lock:
            self._save(c); self._event(cid, "QueryRaised", actor, {"question": question}); self.db.commit()
        return self.get(cid)

    def deny(self, cid: str, actor: str, reason: str, clause: str) -> dict:
        c = self.get(cid)
        if c["state"] not in OPEN:
            raise ClaimError(f"the claim is already {c['state']}")
        self._approver(c, actor, c["requested_by"])
        if not reason.strip() or not clause.strip():
            raise ClaimError("a denial needs a reason and the policy clause it rests on")
        c.update(state="denied")
        with self.lock:
            self._save(c); self._event(cid, "Denied", actor, {"reason": reason, "clause": clause}); self.db.commit()
        return self.get(cid)

    def discharge(self, cid: str, actor: str, bill_text: str, room_days: int | None = None) -> dict:
        from ..bill import parse_bill
        from ..policy import calculate
        c = self.get(cid)
        reimb = c.get("route") == "reimbursement"
        if c["state"] not in ("approved", "query") or (reimb and c["state"] != "query"):
            raise ClaimError("the final bill comes after an approval" if not reimb else "a reimbursement bill can only be sent again after a query")
        return self._assess(c, actor, bill_text, room_days, "FinalBillSubmitted")

    def _assess(self, c: dict, actor: str, bill_text: str, room_days: int | None, event: str) -> dict:
        from ..bill import parse_bill
        from ..policy import calculate
        cid = c["id"]
        reimb = c.get("route") == "reimbursement"
        bill = parse_bill(bill_text)
        if not bill["items"]:
            raise ClaimError("no charge lines could be read from the final bill")
        est = calculate(bill, c["policy"], room_days)
        payable = est["totals"]["payable"]
        proposed = _r(min(payable, c["sum_insured_left"] if reimb else c["approved_total"], c["sum_insured_left"]))
        gap = []
        if (c.get("eligibility") or {}).get("blocking"):
            gap.append("A waiting period is not served for this diagnosis: settle at zero citing the clause, or write why you pay.")
        if not reimb and payable > c["approved_total"] + 0.005:
            gap.append(f"The policy would pay {payable:,.2f} but only {c['approved_total']:,.2f} was approved: "
                       "an enhancement is needed for the rest, or the patient pays it.")
        c.update(state="discharged", final_bill={k: bill[k] for k in ("items", "line_total", "tax", "bill_total", "checks", "risk")},
                 policy_estimate=est["totals"], estimate_steps=est["steps"], proposed_settlement=proposed,
                 patient_share=_r(est["totals"]["billed"] + (est["totals"].get("tax") or 0) - proposed), discharge_notes=gap)
        with self.lock:
            self._save(c)
            self._event(cid, event, actor, {"bill_total": bill.get("bill_total"), "proposed_settlement": proposed,
                                                           "findings": bill["checks"]["findings"], "risk": [r["code"] for r in bill["risk"]]})
            self.db.commit()
        return self.get(cid)

    def settle(self, cid: str, actor: str, amount: float, note: str = "") -> dict:
        c = self.get(cid)
        if c["state"] != "discharged":
            raise ClaimError("settlement comes after the final bill")
        self._approver(c, actor, c["requested_by"])
        cap = c["sum_insured_left"] if c.get("route") == "reimbursement" else min(c["approved_total"], c["sum_insured_left"])
        if (c.get("eligibility") or {}).get("blocking") and amount > 0 and not note.strip():
            raise ClaimError("a waiting period is not served for this diagnosis: settle at zero citing the clause, or write why you pay")
        if amount < 0 or amount > cap + 0.005:
            raise ClaimError(f"the settlement must be between 0 and {cap:,.2f} (approved amount and sum insured left)")
        if not c["documents"]["complete"] and not note.strip():
            raise ClaimError("the claim file is missing " + ", ".join(_docs.DOCS[d].lower() for d in c["documents"]["missing"])
                             + ": request them, or add a note saying why you settle without them")
        if abs(amount - c["proposed_settlement"]) > 0.005 and not note.strip():
            raise ClaimError("the amount differs from the proposed settlement: add a note saying why")
        c.update(state="settled", settled_amount=_r(amount), settled_by=actor)
        with self.lock:
            self._save(c)
            self._event(cid, "Settled", actor, {"amount": c["settled_amount"], "proposed": c["proposed_settlement"], "note": note})
            self.db.commit()
        return self.get(cid)

    # ------------------------------------------------------------------ claim file
    def add_document(self, cid: str, actor: str, doc: str, name: str) -> dict:
        if doc not in _docs.DOCS:
            raise ClaimError(f"unknown document type {doc}")
        c = self.get(cid)
        if c["state"] in ("settled", "denied"):
            raise ClaimError(f"the claim is already {c['state']}")
        c.setdefault("received_docs", {})[doc] = {"name": name[:200], "by": actor, "at": self.now()}
        with self.lock:
            self._save(c); self._event(cid, "DocumentReceived", actor, {"doc": doc, "name": name[:200]}); self.db.commit()
        return self.get(cid)

    def request_documents(self, cid: str, actor: str) -> dict:
        import datetime as dt
        c = self.get(cid)
        missing = c["documents"]["missing"]
        if not missing:
            raise ClaimError("nothing is missing from the claim file")
        out = _docs.letter(c, missing, dt.date.fromtimestamp(self.now()))
        with self.lock:
            stored = dict(c)
            stored["documents_requested"] = {"missing": missing, "remind_on": out["remind_on"], "at": self.now()}
            self._save(stored)
            self._event(cid, "DocumentsRequested", actor, {"missing": missing, "remind_on": out["remind_on"]})
            self.db.commit()
        return {**self.get(cid), "letter": out}

    def reminders_due(self) -> list[dict]:
        import datetime as dt
        today = dt.date.fromtimestamp(self.now()).isoformat()
        out = []
        for (b,) in self.db.execute("SELECT body FROM tpa_claims").fetchall():
            c = json.loads(b)
            req = c.get("documents_requested")
            if not req or c["state"] in ("settled", "denied"):
                continue
            still = [d for d in req["missing"] if d not in (c.get("received_docs") or {})]
            if still and req["remind_on"] <= today:
                out.append({"id": c["id"], "patient": c["patient"], "hospital": c["hospital"], "missing": still,
                            "remind_on": req["remind_on"]})
        return out
