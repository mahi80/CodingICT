"""A cashless claim from pre-authorisation to settlement, as a TPA desk runs it.

  requested --approve--> approved --enhance--> enhancement_requested --approve--> approved
      |                     |                                                         |
      +--query/deny         +--discharge (final bill) --> discharged --settle--> settled
                                                              |--query (back to the hospital)

The system prepares every figure: at discharge it reads the final bill, runs the arithmetic checks and risk indicators,
applies the policy, and proposes a settlement capped by the approved amount and the remaining sum insured. Money is only
ever approved or settled by a person, and never by the person who raised the request. Every step is an event with
actor, time, amount and note.

Storage: PostgreSQL when DATABASE_URL is set (tables tpa_claims, tpa_events, tpa_outbox, one tenant's rows only), else
the SQLite file tpa.sqlite in the workspace: local development and tests. Every step is one transaction: what it read
at its start is still true when it saves, and a step that fails leaves nothing behind.
"""
from __future__ import annotations

import functools
import json
import re
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from ..db import DB, tenant_of
from . import clocks as _clocks
from .eligibility import check as _waiting, coverage as _coverage
from . import documents as _docs

OPEN = {"requested", "approved", "enhancement_requested", "discharged", "query"}
LEVELS = {1: "processor", 2: "team lead", 3: "doctor"}      # the desk's approval ladder (see Claims._may_decide)
CLOSED = {"paid", "denied_final"}
STALE_SEND_SECONDS = 900      # a message still "sending" after this long belongs to a dispatcher that died mid-send

# Written SQLite style; db.store_table adds the tenant and row-level security on PostgreSQL.
TABLES = {
    "tpa_claims": ("id TEXT NOT NULL, created REAL, state TEXT, body TEXT", "id"),
    "tpa_outbox": (("id TEXT NOT NULL, claim TEXT, kind TEXT, payload TEXT, status TEXT, attempts INTEGER, next_at REAL, "
                    "last_error TEXT, created REAL, done_at REAL"), "id"),
    "tpa_events": ("id TEXT NOT NULL, claim TEXT, at REAL, kind TEXT, actor TEXT, body TEXT", "id"),
}
COLUMNS = {table: tuple(part.split()[0] for part in columns.split(",")) for table, (columns, _key) in TABLES.items()}


class ClaimError(ValueError):
    pass


def atomic(fn):
    """The whole method is one transaction (Claims._tx): what it read at its start is still true when it saves, and an
    error leaves nothing behind."""
    @functools.wraps(fn)
    def run(self, *args, **kwargs):
        with self._tx():
            return fn(self, *args, **kwargs)
    return run


def _eligibility(policy, diagnosis, patient, policy_start, admission, declared, member_id) -> dict:
    """Waiting periods and coverage together; either one failing blocks approval without a written reason."""
    w = _waiting(policy, diagnosis, policy_start, admission, declared)
    cov = _coverage({**policy, "policy_start": policy_start or policy.get("policy_start")}, patient, admission, member_id)
    reasons = [f["detail"] for f in w["findings"] if f["status"] == "not_served"] + \
              [f["detail"] for f in cov["findings"] if f["status"] == "fails"]
    return {**w, "coverage": cov, "waiting_blocking": w["blocking"], "blocking": w["blocking"] or cov["blocking"],
            "reasons": reasons,
            "advice": ("Not eligible as requested: " + "; ".join(reasons) + ". Deny citing the clause, or write why you approve.")
            if reasons else w["advice"]}


def _r(x: float) -> float:
    return round(float(x), 2)


class Claims:
    def __init__(self, path: Path):
        self.root = Path(path).parent
        # PostgreSQL when DATABASE_URL is set (the workspace's old tpa.sqlite is carried over once), else the file.
        self.db = DB(Path(path), tenant=tenant_of(self.root))
        self._local = threading.local()
        self._stamps, self._last_stamp = threading.Lock(), 0.0
        for table, (columns, key) in TABLES.items():
            self.db.store_table(table, columns, key=key)
        self.db.adopt_sqlite(Path(path), "tpa_claims", {table: (table, COLUMNS[table]) for table in TABLES})

    # ------------------------------------------------------------------ transactions
    @contextmanager
    def _tx(self):
        """One transaction for a change and everything recorded with it. A block inside another joins it. Writers take
        turns per workspace, across processes too on PostgreSQL, as they did when the store was one SQLite file."""
        if getattr(self._local, "tx", None) is not None:
            yield self._local.tx
            return
        with self.db.transaction() as tx:
            tx.lock("tpa_claims")
            self._local.tx = tx
            try:
                yield tx
            finally:
                self._local.tx = None

    @property
    def _x(self):
        """Where a statement runs: this thread's open transaction, else on its own."""
        return getattr(self._local, "tx", None) or self.db

    def _stamp(self) -> float:
        """The time of a new event. Never the same twice in this process, so ORDER BY at is the order written."""
        with self._stamps:
            self._last_stamp = max(self.now(), self._last_stamp + 1e-6)
            return self._last_stamp

    # ------------------------------------------------------------------ storage
    DERIVED = ("events", "clocks", "clock", "documents", "letter")

    def _save(self, c: dict) -> None:
        c = {k: v for k, v in c.items() if k not in self.DERIVED}
        self._x.execute("INSERT INTO tpa_claims (id, created, state, body) VALUES (?,?,?,?) "
                        f"ON CONFLICT({self.db.key('id')}) DO UPDATE SET state=excluded.state, body=excluded.body",
                        (c["id"], c["created"], c["state"], json.dumps(c)))

    def _event(self, cid: str, kind: str, actor: str | None, body: dict) -> None:
        self._x.execute("INSERT INTO tpa_events (id, claim, at, kind, actor, body) VALUES (?,?,?,?,?,?)",
                        (f"te-{uuid.uuid4().hex[:12]}", cid, self._stamp(), kind, actor, json.dumps(body, default=str)))

    def get(self, cid: str) -> dict:
        r = self._x.execute("SELECT body FROM tpa_claims WHERE id=?", (cid,)).fetchone()
        if not r:
            raise LookupError(f"no claim {cid}")
        c = json.loads(r[0])
        c["events"] = [{"at": e[0], "kind": e[1], "actor": e[2], **json.loads(e[3])} for e in
                       self._x.execute("SELECT at, kind, actor, body FROM tpa_events WHERE claim=? ORDER BY at", (cid,)).fetchall()]
        c["documents"] = _docs.checklist(c.get("route", "cashless"), c.get("received_docs") or {}, bool(c.get("accident")))
        c["clocks"] = _clocks.clocks(c["events"], self.now())
        c["clock"] = _clocks.current(c["clocks"])
        return c

    def now(self) -> float:
        return time.time()

    def _events(self, cid: str) -> list[dict]:
        return [{"at": a, "kind": k} for a, k in
                self._x.execute("SELECT at, kind FROM tpa_events WHERE claim=? ORDER BY at", (cid,)).fetchall()]

    def _all_events(self) -> dict[str, list[dict]]:
        """Every claim's events (time and kind), in order, from one query: lists and summaries need them all."""
        out: dict[str, list[dict]] = {}
        for cid, at, kind in self._x.execute("SELECT claim, at, kind FROM tpa_events ORDER BY at").fetchall():
            out.setdefault(cid, []).append({"at": at, "kind": kind})
        return out

    def timeliness(self) -> dict:
        ids = [r[0] for r in self._x.execute("SELECT id FROM tpa_claims").fetchall()]
        events = self._all_events()
        return _clocks.summary([_clocks.clocks(events.get(i, []), self.now()) for i in ids])

    def list(self, state: str | None = None) -> list[dict]:
        q = "SELECT body FROM tpa_claims" + (" WHERE state=?" if state else "") + " ORDER BY created DESC LIMIT 200"
        rows = self._x.execute(q, (state,) if state else ()).fetchall()
        events = self._all_events() if rows else {}
        out = []
        for (b,) in rows:
            c = json.loads(b)
            ev = events.get(c["id"], [])
            out.append({k: c.get(k) for k in ("id", "created", "state", "route", "patient", "hospital", "policy_id", "approved_total",
                                               "estimate", "proposed_settlement", "settled_amount")})
            out[-1]["clock"] = _clocks.current(_clocks.clocks(ev, self.now()))
            out[-1]["assigned_to"] = c.get("assigned_to")
            out[-1]["level"] = int(c.get("level") or 1)
            out[-1]["waiting_hours"] = round((self.now() - (ev[-1]["at"] if ev else c["created"])) / 3600, 1)
            out[-1]["net_paid"] = (c.get("payment") or {}).get("net")
            out[-1]["waiting_period_blocking"] = bool((c.get("eligibility") or {}).get("blocking"))
        return out

    # ------------------------------------------------------------------ steps
    @atomic
    def request(self, actor: str, patient: str, hospital: str, policy: dict, policy_id: str, diagnosis: str,
                estimate: float, planned_days: int | None = None, encounter_id: str | None = None, policy_start: str | None = None,
                admission_date: str | None = None, declared: list[str] | None = None, member_id: str | None = None) -> dict:
        if estimate <= 0:
            raise ClaimError("the pre-authorisation estimate must be more than zero")
        si = float(policy.get("sum_insured") or 0) - float(policy.get("used_sum_insured") or 0)
        c = {"id": f"tpa-{uuid.uuid4().hex[:10]}", "created": time.time(), "state": "requested", "patient": patient,
             "hospital": hospital, "policy_id": policy_id, "policy": policy, "diagnosis": diagnosis, "encounter_id": encounter_id,
             "estimate": _r(estimate), "planned_days": planned_days, "requested_by": actor, "approved_total": 0.0,
             "sum_insured_left": _r(si), "notes": [], "policy_start": policy_start or policy.get("policy_start"),
             "admission_date": admission_date,
             "eligibility": _eligibility(policy, diagnosis, patient, policy_start, admission_date, declared, member_id)}
        if estimate > si:
            c["notes"].append(f"Estimate {estimate:,.2f} is above the sum insured left ({si:,.2f}); at most {si:,.2f} can be approved.")
        with self._tx():
            self._save(c)
            self._event(c["id"], "PreauthRequested", actor, {"estimate": c["estimate"], "diagnosis": diagnosis})
        return self.get(c["id"])

    @atomic
    def reimburse(self, actor: str, patient: str, hospital: str, policy: dict, policy_id: str, diagnosis: str, bill_text: str,
                  room_days: int | None = None, policy_start: str | None = None, admission_date: str | None = None,
                  declared: list[str] | None = None, accident: bool = False, member_id: str | None = None) -> dict:
        """A claim the patient files after paying the hospital: no pre-auth, no approved amount, no IRDAI hour clock.
        It is assessed straight from the bills, capped by the sum insured left, and needs the reimbursement checklist."""
        si = float(policy.get("sum_insured") or 0) - float(policy.get("used_sum_insured") or 0)
        c = {"id": f"tpa-{uuid.uuid4().hex[:10]}", "created": self.now(), "state": "submitted", "route": "reimbursement",
             "patient": patient, "hospital": hospital, "policy_id": policy_id, "policy": policy, "diagnosis": diagnosis,
             "encounter_id": None, "estimate": 0.0, "planned_days": room_days, "requested_by": actor, "approved_total": 0.0,
             "sum_insured_left": _r(si), "notes": [], "policy_start": policy_start or policy.get("policy_start"),
             "admission_date": admission_date, "accident": accident,
             "eligibility": _eligibility(policy, diagnosis, patient, policy_start, admission_date, declared, member_id)}
        self._save(c)
        return self._assess(c, actor, bill_text, room_days, "ReimbursementSubmitted")   # an error undoes the save too

    def _approver(self, c: dict, actor: str | None, raised_by: str | None) -> None:
        if not actor:
            raise ClaimError("an approval needs a named person")
        def person(a: str) -> str:  # "user:a@h.example" (a verified hospital user) is the same person as "a@h.example"
            return a.lower().split(":", 1)[1] if a.lower().startswith("user:") else a.lower()
        if raised_by and person(actor) == person(raised_by):
            raise ClaimError("the person who raised a request cannot approve it")

    @staticmethod
    def _limit(amount: float, limit: float | None, what: str, needs: str | None = None) -> None:
        """`needs`: who can do the step when this person cannot (the level whose limit covers the amount)."""
        if limit is not None and amount > limit + 0.005:
            raise ClaimError(f"{amount:,.2f} is above your {what} limit of {limit:,.2f}: pass the claim up, "
                             f"a {needs or 'team lead'} must do this step")

    # ------------------------------------------------------------------ the approval ladder
    # A claim waits at level 1 (a processor) unless someone passed it up: to a team lead (2), then to a doctor (3).
    # Passing up asks for a second person, so whoever passed it up does not decide it there. A decision ends the
    # wait: the next step of the claim starts at level 1 again, and its amount decides who may take it.
    @staticmethod
    def _waiting_level(c: dict) -> int:
        return int(c.get("level") or 1)

    def _may_decide(self, c: dict, actor: str, level: int | None) -> None:
        """`level`: the level of the person deciding (None when nobody is signed in, or for the system's own steps)."""
        at = self._waiting_level(c)
        if level is not None and level < at:
            raise ClaimError(f"this claim is waiting for a {LEVELS[at]}: it was passed up, and a {LEVELS[level]} cannot decide it")
        last = (c.get("passed") or [None])[-1]
        if at > 1 and last and last.get("to") == at and last.get("action") == "up" and \
                str(last.get("by") or "").lower() == str(actor or "").lower():
            raise ClaimError("you passed this claim up yourself: another person at that level decides it")

    def _move(self, cid: str, actor: str, note: str, step: int, level: int | None) -> dict:
        c = self.get(cid)
        if c["state"] not in OPEN:
            raise ClaimError(f"the claim is already {c['state']}")
        at = self._waiting_level(c)
        to = at + step
        if to > max(LEVELS):
            raise ClaimError("there is no level above the doctor")
        if to < 1:
            raise ClaimError("this claim is at the first level: there is no level to send it back to")
        if level is not None and level < at:
            raise ClaimError(f"this claim is waiting for a {LEVELS[at]}: a {LEVELS[level]} cannot move it")
        if len((note or "").strip()) < 3:
            raise ClaimError("say why you are passing it up: the next person reads this first" if step > 0
                             else "say why you are sending it back: the next person reads this first")
        hop = {"action": "up" if step > 0 else "back", "from": at, "to": to, "by": actor, "note": note.strip()[:1000],
               "at": self.now()}
        c["passed"] = (c.get("passed") or []) + [hop]
        c["level"] = to
        with self._tx():
            self._save(c)
            self._event(cid, "PassedUp" if step > 0 else "SentBack", actor, {"from": at, "to": to, "note": hop["note"]})
        return self.get(cid)

    @atomic
    def pass_up(self, cid: str, actor: str, reason: str, level: int | None = None) -> dict:
        """One level up, with the reason the next person reads first."""
        return self._move(cid, actor, reason, +1, level)

    @atomic
    def send_back(self, cid: str, actor: str, note: str, level: int | None = None) -> dict:
        """One level down, with a note."""
        return self._move(cid, actor, note, -1, level)

    @atomic
    def approve(self, cid: str, actor: str, amount: float, note: str = "", limit: float | None = None,
                level: int | None = None, needs: str | None = None) -> dict:
        c = self.get(cid)
        if c["state"] not in ("requested", "enhancement_requested", "query"):
            raise ClaimError(f"nothing to approve: the claim is {c['state']}")
        if c.get("route") == "reimbursement":
            raise ClaimError("a reimbursement claim is settled from its bills, not approved in advance")
        self._approver(c, actor, c.get("enhancement_by") if c["state"] == "enhancement_requested" else c["requested_by"])
        self._may_decide(c, actor, level)
        if amount <= 0:
            raise ClaimError("the approved amount must be more than zero")
        if amount > c["sum_insured_left"] + 0.005:
            raise ClaimError(f"{amount:,.2f} is above the sum insured left ({c['sum_insured_left']:,.2f})")
        if (c.get("eligibility") or {}).get("blocking") and c["state"] in ("requested", "query") and not note.strip():
            raise ClaimError("the eligibility check failed (" + "; ".join(c["eligibility"].get("reasons") or ["waiting period"])
                             + "): deny citing the clause, or write why you are approving anyway")
        self._limit(amount, limit, "approval", needs)
        kind = "EnhancementApproved" if c["state"] == "enhancement_requested" else "PreauthApproved"
        if kind == "EnhancementApproved" and amount < c["approved_total"] - 0.005:
            raise ClaimError(f"an enhancement cannot lower the approved amount ({c['approved_total']:,.2f}); deny the enhancement instead")
        prev = c["approved_total"]
        c["approvals"] = (c.get("approvals") or []) + [{
            "kind": "enhancement" if kind == "EnhancementApproved" else "initial", "requested": c["estimate"],
            "approved": _r(amount), "previous": prev, "delta": _r(amount - prev), "by": actor, "at": self.now(), "note": note,
            "reason": (c.get("pending_enhancement") or {}).get("reason") if kind == "EnhancementApproved" else None,
            "documents": (c.get("pending_enhancement") or {}).get("documents") if kind == "EnhancementApproved" else None}]
        c.pop("pending_enhancement", None)
        c.pop("level", None)                  # decided: the claim's next step starts at the first level again
        c.update(state="approved", approved_total=_r(amount))
        with self._tx():
            self._save(c); self._event(cid, kind, actor, {"approved_total": c["approved_total"], "note": note})
        return self.get(cid)

    @atomic
    def enhance(self, cid: str, actor: str, new_estimate: float, reason: str, documents: list[str] | None = None) -> dict:
        c = self.get(cid)
        if c["state"] != "approved":
            raise ClaimError("an enhancement can only follow an approval")
        if new_estimate <= c["approved_total"]:
            raise ClaimError("the new estimate must be above the amount already approved")
        if not reason.strip():
            raise ClaimError("say why more is needed (for example, a longer stay or a change of procedure)")
        c.update(state="enhancement_requested", estimate=_r(new_estimate), enhancement_by=actor,
                 pending_enhancement={"reason": reason, "documents": [d[:200] for d in (documents or [])][:20],
                                      "previous_estimate": c["estimate"], "at": self.now()})
        with self._tx():
            self._save(c); self._event(cid, "EnhancementRequested", actor, {"estimate": c["estimate"], "reason": reason})
        return self.get(cid)

    @atomic
    def query(self, cid: str, actor: str, question: str) -> dict:
        c = self.get(cid)
        if c["state"] not in ("requested", "enhancement_requested", "discharged"):
            raise ClaimError(f"no open step to query: the claim is {c['state']}")
        if not question.strip():
            raise ClaimError("write the question for the hospital")
        c.update(state="query", query_from=c["state"])
        with self._tx():
            self._save(c); self._event(cid, "QueryRaised", actor, {"question": question})
        return self.get(cid)

    @atomic
    def deny(self, cid: str, actor: str, reason: str, clause: str, level: int | None = None) -> dict:
        c = self.get(cid)
        if c["state"] not in OPEN:
            raise ClaimError(f"the claim is already {c['state']}")
        self._approver(c, actor, c["requested_by"])
        self._may_decide(c, actor, level)
        if not reason.strip() or not clause.strip():
            raise ClaimError("a denial needs a reason and the policy clause it rests on")
        c.pop("level", None)
        c.update(state="denied")
        with self._tx():
            self._save(c); self._event(cid, "Denied", actor, {"reason": reason, "clause": clause})
        return self.get(cid)

    @atomic
    def discharge(self, cid: str, actor: str, bill_text: str, room_days: int | None = None) -> dict:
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
            gap.append("Not eligible as requested (" + "; ".join(c["eligibility"].get("reasons") or ["waiting period"])
                       + "): settle at zero citing the clause, or write why you pay.")
        if not reimb and payable > c["approved_total"] + 0.005:
            gap.append(f"The policy would pay {payable:,.2f} but only {c['approved_total']:,.2f} was approved: "
                       "an enhancement is needed for the rest, or the patient pays it.")
        risky = [r["what"] for r in bill["risk"]]
        if len(risky) >= 2 and not c.get("investigation"):
            c.update(investigation_suggested=True, investigation_suggested_reasons=risky)
        c.update(state="discharged", final_bill={k: bill[k] for k in ("items", "line_total", "tax", "bill_total", "checks", "risk")},
                 policy_estimate=est["totals"], estimate_steps=est["steps"], proposed_settlement=proposed,
                 estimate_lines=[{k: l[k] for k in ("description", "billed", "allowed", "reasons")} for l in est["lines"]],
                 patient_share=_r(est["totals"]["billed"] + (est["totals"].get("tax") or 0) - proposed), discharge_notes=gap)
        with self._tx():
            self._save(c)
            self._event(cid, event, actor, {"bill_total": bill.get("bill_total"), "proposed_settlement": proposed,
                                                           "findings": bill["checks"]["findings"], "risk": [r["code"] for r in bill["risk"]]})
        return self.get(cid)

    @atomic
    def settle(self, cid: str, actor: str, amount: float, note: str = "", limit: float | None = None,
               level: int | None = None, needs: str | None = None) -> dict:
        c = self.get(cid)
        if c["state"] != "discharged":
            raise ClaimError("settlement comes after the final bill")
        self._approver(c, actor, c["requested_by"])
        self._may_decide(c, actor, level)
        if (c.get("investigation") or {}).get("status") in ("referred", "in_progress"):
            raise ClaimError("the claim is under investigation: close the investigation before settling")
        self._limit(amount, limit, "settlement", needs)
        cap = c["sum_insured_left"] if c.get("route") == "reimbursement" else min(c["approved_total"], c["sum_insured_left"])
        if (c.get("eligibility") or {}).get("blocking") and amount > 0 and not note.strip():
            raise ClaimError("the eligibility check failed (" + "; ".join(c["eligibility"].get("reasons") or ["waiting period"])
                             + "): settle at zero citing the clause, or write why you pay")
        if amount < 0 or amount > cap + 0.005:
            raise ClaimError(f"the settlement must be between 0 and {cap:,.2f} (approved amount and sum insured left)")
        if not c["documents"]["complete"] and not note.strip():
            raise ClaimError("the claim file is missing " + ", ".join(_docs.DOCS[d].lower() for d in c["documents"]["missing"])
                             + ": request them, or add a note saying why you settle without them")
        if abs(amount - c["proposed_settlement"]) > 0.005 and not note.strip():
            raise ClaimError("the amount differs from the proposed settlement: add a note saying why")
        c.pop("level", None)
        c.update(state="settled", settled_amount=_r(amount), settled_by=actor)
        with self._tx():
            self._save(c)
            self._event(cid, "Settled", actor, {"amount": c["settled_amount"], "proposed": c["proposed_settlement"], "note": note})
        return self.get(cid)

    # ------------------------------------------------------------------ claim file
    @atomic
    def add_document(self, cid: str, actor: str, doc: str, name: str) -> dict:
        if doc not in _docs.DOCS:
            raise ClaimError(f"unknown document type {doc}")
        c = self.get(cid)
        if c["state"] in ("settled", "denied"):
            raise ClaimError(f"the claim is already {c['state']}")
        c.setdefault("received_docs", {})[doc] = {"name": name[:200], "by": actor, "at": self.now()}
        with self._tx():
            self._save(c); self._event(cid, "DocumentReceived", actor, {"doc": doc, "name": name[:200]})
        return self.get(cid)

    @atomic
    def request_documents(self, cid: str, actor: str) -> dict:
        import datetime as dt
        c = self.get(cid)
        missing = c["documents"]["missing"]
        if not missing:
            raise ClaimError("nothing is missing from the claim file")
        out = _docs.letter(c, missing, dt.date.fromtimestamp(self.now()))
        with self._tx():
            stored = dict(c)
            stored["documents_requested"] = {"missing": missing, "remind_on": out["remind_on"], "at": self.now()}
            self._save(stored)
            self._event(cid, "DocumentsRequested", actor, {"missing": missing, "remind_on": out["remind_on"]})
        return {**self.get(cid), "letter": out}

    def reminders_due(self) -> list[dict]:
        import datetime as dt
        today = dt.date.fromtimestamp(self.now()).isoformat()
        out = []
        for (b,) in self._x.execute("SELECT body FROM tpa_claims").fetchall():
            c = json.loads(b)
            req = c.get("documents_requested")
            if not req or c["state"] in ("settled", "denied"):
                continue
            still = [d for d in req["missing"] if d not in (c.get("received_docs") or {})]
            if still and req["remind_on"] <= today:
                out.append({"id": c["id"], "patient": c["patient"], "hospital": c["hospital"], "missing": still,
                            "remind_on": req["remind_on"]})
        return out

    # ------------------------------------------------------------------ investigation (suspected fraud or abuse)
    @atomic
    def refer(self, cid: str, actor: str, reasons: list[str], note: str = "") -> dict:
        """Refer a claim for investigation. Risk indicators are prompts, not findings: the referral says why."""
        c = self.get(cid)
        if c["state"] in ("paid", "denied_final"):
            raise ClaimError(f"the claim is already {c['state']}")
        if (c.get("investigation") or {}).get("status") in ("referred", "in_progress"):
            raise ClaimError("this claim is already under investigation")
        reasons = [r.strip()[:300] for r in reasons if r and r.strip()]
        if not reasons:
            raise ClaimError("give at least one reason for the referral")
        c["investigation"] = {"status": "referred", "reasons": reasons, "note": note, "referred_by": actor, "at": self.now(),
                              "assigned_to": None, "findings": [], "outcome": None}
        with self._tx():
            self._save(c); self._event(cid, "ReferredForInvestigation", actor, {"reasons": reasons})
        return self.get(cid)

    @atomic
    def investigate(self, cid: str, actor: str, finding: str | None = None, assign_to: str | None = None) -> dict:
        c = self.get(cid)
        inv = c.get("investigation") or {}
        if inv.get("status") not in ("referred", "in_progress"):
            raise ClaimError("there is no open investigation")
        if assign_to:
            inv["assigned_to"] = assign_to.strip().lower()
        if finding and finding.strip():
            inv["findings"].append({"text": finding.strip()[:2000], "by": actor, "at": self.now()})
        inv["status"] = "in_progress"
        c["investigation"] = inv
        with self._tx():
            self._save(c)
            self._event(cid, "InvestigationUpdated", actor, {"assigned_to": inv["assigned_to"], "finding": (finding or "")[:300]})
        return self.get(cid)

    @atomic
    def close_investigation(self, cid: str, actor: str, outcome: str, note: str) -> dict:
        c = self.get(cid)
        inv = c.get("investigation") or {}
        if inv.get("status") not in ("referred", "in_progress"):
            raise ClaimError("there is no open investigation")
        if outcome not in ("cleared", "confirmed", "inconclusive"):
            raise ClaimError("outcome must be cleared, confirmed or inconclusive")
        if actor.lower() == (inv.get("referred_by") or "").lower():
            raise ClaimError("the person who referred the claim cannot close the investigation")
        if not note.strip():
            raise ClaimError("write the conclusion and what it rests on")
        inv.update(status="closed", outcome=outcome, closed_by=actor, closed_at=self.now(), conclusion=note)
        c["investigation"] = inv
        with self._tx():
            self._save(c); self._event(cid, "InvestigationClosed", actor, {"outcome": outcome, "note": note})
        return self.get(cid)

    def investigations(self) -> list[dict]:
        out = []
        for (b,) in self._x.execute("SELECT body FROM tpa_claims").fetchall():
            c = json.loads(b)
            inv = c.get("investigation")
            if inv or c.get("investigation_suggested"):
                out.append({"id": c["id"], "patient": c["patient"], "hospital": c["hospital"], "state": c["state"],
                            "status": (inv or {}).get("status", "suggested"), "reasons": (inv or {}).get("reasons")
                            or c.get("investigation_suggested_reasons"), "assigned_to": (inv or {}).get("assigned_to"),
                            "outcome": (inv or {}).get("outcome")})
        return out

    # ------------------------------------------------------------------ outbound messages (same database as the claim)
    def _enqueue(self, cid: str, kind: str, payload: dict, key: str) -> None:
        """Called inside the claim's own transaction, so the state change and the message commit together or not at
        all. `key` is the idempotency key: the same key is never queued twice."""
        self._x.execute(f"INSERT INTO tpa_outbox ({', '.join(COLUMNS['tpa_outbox'])}) VALUES (?,?,?,?,?,?,?,?,?,?) "
                        "ON CONFLICT DO NOTHING",
                        (key, cid, kind, json.dumps(payload), "queued", 0, self.now(), None, self.now(), None))

    @atomic
    def enqueue(self, cid: str, kind: str, payload: dict, key: str, event: tuple[str, str, dict] | None = None) -> None:
        with self._tx():
            if event:
                self._event(cid, *event)
            self._enqueue(cid, kind, payload, key)

    def outbox(self, status: str | None = None) -> list[dict]:
        q = "SELECT id, claim, kind, payload, status, attempts, next_at, last_error, created, done_at FROM tpa_outbox"
        rows = self._x.execute(q + (" WHERE status=?" if status else "") + " ORDER BY created", (status,) if status else ()).fetchall()
        keys = ("id", "claim", "kind", "payload", "status", "attempts", "next_at", "last_error", "created", "done_at")
        return [{**dict(zip(keys, r)), "payload": json.loads(r[3])} for r in rows]

    def _take(self, mid: str) -> bool:
        """Mark a queued message as being sent. One dispatcher gets it; any other finds it taken and leaves it."""
        with self._tx():
            return self._x.execute("UPDATE tpa_outbox SET status='sending', next_at=? WHERE id=? AND status='queued'",
                                   (self.now(), mid)).rowcount == 1

    def _interrupted_sends(self) -> None:
        """A message still 'sending' long after it was taken belongs to a dispatcher that died mid-send. Nobody knows
        whether it went out, so it becomes 'unknown': a person checks before any resend, as after a timeout."""
        old = (self.now() - STALE_SEND_SECONDS,)
        if not self._x.execute("SELECT 1 FROM tpa_outbox WHERE status='sending' AND next_at<?", old).fetchone():
            return
        why = "the send was interrupted before its result was recorded"
        with self._tx():
            for mid, cid, kind in self._x.execute("SELECT id, claim, kind FROM tpa_outbox WHERE status='sending' AND next_at<?", old).fetchall():
                self._x.execute("UPDATE tpa_outbox SET status='unknown', attempts=attempts+1, last_error=? WHERE id=?", (why, mid))
                self._event(cid, "MessageOutcomeUnknown", "system", {"message": mid, "message_kind": kind, "error": why})

    def dispatch(self, senders: dict, max_attempts: int = 5) -> dict:
        """Send due messages. senders[kind](payload) returns normally on success, raises TimeoutError when the outcome is
        unknown (never retried blindly: a person reconciles it), and raises anything else for a retryable failure.
        A message is taken before it is sent, so two dispatchers never send the same one, and no transaction is open
        while the sender talks to the other side."""
        done = {"sent": 0, "retry": 0, "failed": 0, "unknown": 0, "skipped": 0}
        self._interrupted_sends()
        for m in self.outbox("queued"):
            if m["next_at"] > self.now():
                continue
            fn = senders.get(m["kind"])
            if fn is None:
                done["skipped"] += 1                     # no connector configured for this kind: stays queued, visible
                continue
            if not self._take(m["id"]):
                continue                                 # another dispatcher took it between the list and here
            try:
                fn(m["payload"])
                status, err = "sent", None
            except TimeoutError as e:
                status, err = "unknown", f"no answer: {e}"
            except Exception as e:  # retryable
                status, err = ("failed" if m["attempts"] + 1 >= max_attempts else "queued"), f"{type(e).__name__}: {str(e)[:200]}"
            backoff = min(3600, 30 * 2 ** m["attempts"])
            with self._tx():
                self._x.execute("UPDATE tpa_outbox SET status=?, attempts=attempts+1, next_at=?, last_error=?, done_at=? WHERE id=?",
                                (status, self.now() + backoff, err, self.now() if status == "sent" else None, m["id"]))
                self._event(m["claim"], {"sent": "MessageSent", "unknown": "MessageOutcomeUnknown", "failed": "MessageFailed"}
                            .get(status, "MessageRetry"), "system", {"message": m["id"], "message_kind": m["kind"], "error": err})
            done["sent" if status == "sent" else "retry" if status == "queued" else status] += 1
        return done

    @atomic
    def resolve_message(self, mid: str, actor: str, outcome: str, note: str) -> dict:
        """A person settles an 'unknown' or 'failed' message after checking with the other side."""
        if outcome not in ("sent", "requeue", "cancelled"):
            raise ClaimError("outcome must be sent, requeue or cancelled")
        if not note.strip():
            raise ClaimError("write what you checked")
        r = self._x.execute("SELECT claim, status FROM tpa_outbox WHERE id=?", (mid,)).fetchone()
        if not r:
            raise LookupError(f"no message {mid}")
        if r[1] not in ("unknown", "failed"):
            raise ClaimError("only an unknown or failed message needs resolving")
        with self._tx():
            self._x.execute("UPDATE tpa_outbox SET status=?, next_at=?, done_at=? WHERE id=?",
                            ("queued" if outcome == "requeue" else outcome, self.now(), self.now(), mid))
            self._event(r[0], "MessageResolved", actor, {"message": mid, "outcome": outcome, "note": note})
        return next(m for m in self.outbox() if m["id"] == mid)

    @atomic
    def record(self, cid: str, kind: str, actor: str, body: dict) -> None:
        with self._tx():
            self._event(cid, kind, actor, body)

    @atomic
    def set_contacts(self, cid: str, actor: str, hospital_email: str | None, patient_email: str | None) -> dict:
        c = self.get(cid)
        for k, v in (("hospital_email", hospital_email), ("patient_email", patient_email)):
            if v is not None:
                v = v.strip().lower()
                if v and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", v):
                    raise ClaimError(f"{v} is not an email address")
                c[k] = v or None
        with self._tx():
            self._save(c); self._event(cid, "ContactsUpdated", actor, {})
        return self.get(cid)

    @atomic
    def set_hospital_org(self, cid: str, actor: str, org: dict) -> dict:
        """Record the verified hospital organisation behind a claim; later hospital acts must come from its members."""
        c = self.get(cid)
        if c.get("hospital_org") and c["hospital_org"]["id"] != org["id"]:
            raise ClaimError("this claim already belongs to another hospital organisation")
        c["hospital_org"] = {"id": org["id"], "name": org.get("name"), "verified": True}
        with self._tx():
            self._save(c); self._event(cid, "HospitalVerified", actor, {"organisation": org["id"]})
        return self.get(cid)

    # ------------------------------------------------------------------ work assignment
    @atomic
    def assign(self, cid: str, actor: str, to: str | None) -> dict:
        c = self.get(cid)
        if c["state"] in ("paid", "denied"):
            raise ClaimError(f"the claim is already {c['state']}")
        to = (to or "").strip().lower() or None
        c["assigned_to"] = to
        with self._tx():
            self._save(c); self._event(cid, "Assigned" if to else "Unassigned", actor, {"to": to})
        return self.get(cid)

    # ------------------------------------------------------------------ payment and reconciliation
    @atomic
    def instruct_payment(self, cid: str, actor: str, tds_pct: float = 0.0, note: str = "") -> dict:
        """Step 1: a payment instruction to the bank or finance system. Nothing is paid until a confirmation arrives.
        One instruction may be open at a time, so a retry can never pay twice."""
        c = self.get(cid)
        if c["state"] not in ("settled", "payment_failed"):
            raise ClaimError("a payment instruction comes after settlement (or after a failed payment)")
        if actor.lower() == (c.get("settled_by") or "").lower():
            raise ClaimError("the person who settled the claim cannot also release its payment")
        if not 0 <= tds_pct <= 30:
            raise ClaimError("TDS rate must be between 0 and 30 percent")
        gross = c["settled_amount"]
        tds = _r(gross * tds_pct / 100)
        payee = c["hospital"] if c.get("route") != "reimbursement" else c["patient"]
        tries = len(c.get("payment_history") or [])
        ins = {"instruction_id": f"{cid}-p{tries + 1}", "gross": gross, "tds_pct": tds_pct, "tds": tds, "net": _r(gross - tds),
               "payee": payee, "instructed_by": actor, "instructed_at": self.now(), "status": "instructed", "reconciled": False}
        c.update(state="payment_instructed", payment=ins)
        with self._tx():
            self._save(c)
            self._event(cid, "PaymentInstructed", actor, {"amount": ins["net"], "instruction_id": ins["instruction_id"],
                                                          "tds": tds, "note": note})
            self._enqueue(cid, "payment_instruction", {"instruction_id": ins["instruction_id"], "payee": payee,
                                                        "amount": ins["net"], "tds": tds}, key=ins["instruction_id"])
        return self.get(cid)

    @atomic
    def confirm_payment(self, cid: str, actor: str, utr: str, paid_on: str, amount: float | None = None) -> dict:
        """Step 2: the bank's confirmation (UTR and date). The same UTR again is accepted once and ignored after."""
        import datetime as dt
        c = self.get(cid)
        p = c.get("payment") or {}
        if c["state"] == "paid" and p.get("utr") == (utr or "").upper():
            return c                                                   # duplicate confirmation: no second payment
        if c["state"] != "payment_instructed":
            raise ClaimError("there is no open payment instruction to confirm")
        if not re.fullmatch(r"[A-Za-z0-9]{6,30}", utr or ""):
            raise ClaimError("enter the bank reference (UTR): 6 to 30 letters or digits")
        dt.date.fromisoformat(paid_on)
        if amount is not None and abs(amount - p["net"]) >= 0.01:
            raise ClaimError(f"the bank paid {amount:,.2f} but the instruction was for {p['net']:,.2f}: mark it failed or investigate")
        p.update(status="paid", utr=utr.upper(), paid_on=paid_on, confirmed_by=actor, confirmed_at=self.now())
        c.update(state="paid", payment=p)
        with self._tx():
            self._save(c); self._event(cid, "PaymentConfirmed", actor, {"amount": p["net"], "utr": p["utr"]})
        out = self.get(cid)
        out["advice"] = payment_advice(out)
        return out

    @atomic
    def fail_payment(self, cid: str, actor: str, reason: str) -> dict:
        """The bank rejected or returned the payment. The claim stays settled; a new instruction can be raised."""
        c = self.get(cid)
        if c["state"] not in ("payment_instructed", "paid"):
            raise ClaimError("there is no payment to mark as failed")
        if not reason.strip():
            raise ClaimError("say why the payment failed (for example, wrong account or returned by the bank)")
        p = {**c["payment"], "status": "failed", "failed_reason": reason, "failed_at": self.now()}
        c["payment_history"] = (c.get("payment_history") or []) + [p]
        c.update(state="payment_failed", payment=None)
        with self._tx():
            self._save(c); self._event(cid, "PaymentFailed", actor, {"reason": reason, "instruction_id": p["instruction_id"]})
        return self.get(cid)

    @atomic
    def pay(self, cid: str, actor: str, utr: str, paid_on: str, tds_pct: float = 0.0, note: str = "") -> dict:
        """Kept for older callers: an instruction and its confirmation recorded together by the same person."""
        self.instruct_payment(cid, actor, tds_pct, note)
        return self.confirm_payment(cid, actor, utr, paid_on)

    # ------------------------------------------------------------------ denial letter, appeal, grievance
    APPEAL_DAYS = 30

    def denial_letter(self, cid: str) -> dict:
        import datetime as dt
        c = self.get(cid)
        d = next((e for e in reversed(c["events"]) if e["kind"] == "Denied"), None)
        if not d:
            raise ClaimError("this claim has not been denied")
        on = dt.date.fromtimestamp(d["at"])
        by = on + dt.timedelta(days=c.get("appeal_days", self.APPEAL_DAYS))
        text = "\n".join([
            f"Claim {c['id']}: decision", f"Patient: {c['patient']}    Hospital: {c['hospital']}    Policy: {c['policy_id']}",
            f"Date: {on.isoformat()}", "",
            "The claim is not payable as requested.", f"Reason: {d.get('reason')}", f"Policy clause: {d.get('clause')}", "",
            *[f"Finding: {r}" for r in (c.get("eligibility") or {}).get("reasons", [])],
            "", f"If you disagree, ask for a review by {by.isoformat()} quoting the claim number, with any documents that support it.",
            "If the review does not resolve it, you can complain to the insurer's grievance officer, and after that to the "
            "Insurance Ombudsman.", ""])
        return {"text": text, "appeal_by": by.isoformat(), "reason": d.get("reason"), "clause": d.get("clause")}

    @atomic
    def appeal(self, cid: str, actor: str, grounds: str) -> dict:
        import datetime as dt
        c = self.get(cid)
        if c["state"] != "denied":
            raise ClaimError("only a denied claim can be appealed")
        if not grounds.strip():
            raise ClaimError("write the grounds for the appeal")
        letter = self.denial_letter(cid)
        late = dt.date.fromtimestamp(self.now()).isoformat() > letter["appeal_by"]
        c.update(state="appeal", appeal={"grounds": grounds, "by": actor, "at": self.now(), "late": late,
                                         "denied_by": next(e["actor"] for e in reversed(c["events"]) if e["kind"] == "Denied")})
        with self._tx():
            self._save(c); self._event(cid, "AppealRaised", actor, {"grounds": grounds, "late": late})
        return self.get(cid)

    @atomic
    def decide_appeal(self, cid: str, actor: str, outcome: str, note: str) -> dict:
        c = self.get(cid)
        if c["state"] != "appeal":
            raise ClaimError("there is no open appeal")
        if outcome not in ("upheld", "overturned"):
            raise ClaimError("outcome must be 'upheld' (denial stands) or 'overturned' (claim reopens)")
        if actor.lower() == (c["appeal"]["denied_by"] or "").lower():
            raise ClaimError("the person who denied the claim cannot decide its appeal")
        if not note.strip():
            raise ClaimError("write the reason for the appeal decision")
        back = "discharged" if c.get("final_bill") else "requested"
        c["appeal"].update(outcome=outcome, decided_by=actor, decided_at=self.now(), note=note)
        c.update(state=back if outcome == "overturned" else "denied_final")
        with self._tx():
            self._save(c); self._event(cid, "AppealDecided", actor, {"outcome": outcome, "note": note})
        return self.get(cid)

    @atomic
    def grievance(self, cid: str, actor: str, text: str, channel: str = "insurer grievance cell") -> dict:
        c = self.get(cid)
        if not text.strip():
            raise ClaimError("write what the complaint is about")
        c["grievances"] = (c.get("grievances") or []) + [{"text": text, "channel": channel, "by": actor, "at": self.now()}]
        with self._tx():
            self._save(c); self._event(cid, "GrievanceRecorded", actor, {"channel": channel, "text": text})
        return self.get(cid)

    @atomic
    def reconcile(self, rows: list[dict], actor: str, days: int = 3) -> dict:
        """Match bank statement credits/debits to recorded payments: by UTR first, then by exact amount within `days`."""
        import datetime as dt
        paid = []
        for (b,) in self._x.execute("SELECT body FROM tpa_claims WHERE state IN ('paid','payment_instructed')").fetchall():
            paid.append(json.loads(b))
        open_ = {c["id"]: c for c in paid if c.get("payment") and not c["payment"].get("reconciled")}
        matched, unmatched_rows = [], []
        for r in rows:
            ref = str(r.get("ref") or "").upper().strip()
            amt = float(str(r.get("amount") or "0").replace(",", ""))
            hit = next((c for c in open_.values() if ref and ref == c["payment"].get("utr")), None)
            how = "UTR"
            if hit is None:
                try:
                    d = dt.date.fromisoformat(str(r.get("date"))[:10])
                except ValueError:
                    d = None
                def _when(c):
                    p = c["payment"]
                    return dt.date.fromisoformat(p["paid_on"]) if p.get("paid_on") else dt.date.fromtimestamp(p["instructed_at"])
                cands = [c for c in open_.values() if abs(c["payment"]["net"] - abs(amt)) < 0.01 and d is not None
                         and abs((_when(c) - d).days) <= days]
                hit = cands[0] if len(cands) == 1 else None
                how = "amount and date"
            if hit is None:
                unmatched_rows.append(r)
                continue
            if abs(hit["payment"]["net"] - abs(amt)) >= 0.01:
                unmatched_rows.append({**r, "why": f"UTR matches {hit['id']} but the amount differs ({hit['payment']['net']:,.2f})"})
                continue
            if hit["state"] == "payment_instructed":          # the statement is the bank's confirmation
                ref_ok = re.fullmatch(r"[A-Za-z0-9]{6,30}", ref or "")
                hit["payment"].update(status="paid", utr=ref if ref_ok else f"STMT{str(r.get('date'))[:10].replace('-', '')}",
                                      paid_on=str(r.get("date"))[:10], confirmed_by=f"statement:{actor}")
                hit["state"] = "paid"
            hit["payment"]["reconciled"] = True
            hit["payment"]["reconciled_by"] = how
            with self._tx():
                self._save(hit); self._event(hit["id"], "Reconciled", actor, {"how": how, "ref": ref})
            matched.append({"claim": hit["id"], "payee": hit["payment"]["payee"], "amount": hit["payment"]["net"], "how": how})
            open_.pop(hit["id"])
        return {"matched": matched, "statement_rows_unmatched": unmatched_rows,
                "payments_not_in_statement": [{"claim": c["id"], "payee": c["payment"]["payee"], "amount": c["payment"]["net"],
                                               "utr": c["payment"].get("utr"), "paid_on": c["payment"].get("paid_on"),
                                               "status": c["payment"]["status"]} for c in open_.values()]}


def payment_advice(c: dict) -> str:
    p = c["payment"]
    return "\n".join([
        f"Payment advice for claim {c['id']}",
        f"Patient: {c['patient']}    Hospital: {c['hospital']}",
        f"Paid to: {p['payee']}    Date: {p['paid_on']}    Bank reference (UTR): {p['utr']}",
        "",
        f"Settled amount          {p['gross']:>14,.2f}",
        f"TDS at {p['tds_pct']:g}%            {-p['tds']:>14,.2f}",
        f"Amount paid             {p['net']:>14,.2f}",
        "",
        "Deductions from the bill are listed in the settlement letter with their policy clauses.",
    ])


def settlement_letter(c: dict) -> str:
    lines = [f"Claim {c['id']}: settlement", f"Patient: {c['patient']}    Hospital: {c['hospital']}    Policy: {c['policy_id']}", ""]
    total = (c.get("final_bill") or {}).get("bill_total")
    if total is not None:
        lines.append(f"Bill total              {float(total):>14,.2f}")
    lines.append(f"Settled amount          {c['settled_amount']:>14,.2f}")
    cuts = [l for l in c.get("estimate_lines") or [] if l["billed"] - l["allowed"] > 0.005]
    if cuts:
        lines += ["", "Deductions:"]
        lines += [f"  {l['description']}: billed {l['billed']:,.2f}, paid {l['allowed']:,.2f} ({'; '.join(l['reasons'])})" for l in cuts]
    pe = c.get("policy_estimate") or {}
    if pe.get("copay"):
        lines.append(f"  Co-pay: {pe['copay']:,.2f}")
    if c.get("proposed_settlement") is not None and abs(c["settled_amount"] - c["proposed_settlement"]) > 0.005:
        note = next((e.get("note") for e in reversed(c.get("events") or []) if e["kind"] == "Settled"), "")
        lines.append(f"  Changed from the calculated {c['proposed_settlement']:,.2f}: {note}")
    lines += ["", "The amount not settled is payable by the patient unless another policy covers it.", ""]
    return "\n".join(lines)
