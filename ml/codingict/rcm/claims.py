"""US professional claims from a coded encounter to payment: build, validate, submit through a clearinghouse adapter,
apply 999 / 277CA / 835, and work denials.

States: ready -> submitted -> accepted (999) -> acknowledged (277CA) -> paid | partially_paid | denied -> closed
        with rejected_999 / rejected_277 (fix and resubmit), corrected (replaced by a frequency-7 claim), appealed,
        written_off. Each submission and its interchange are kept; the outbound file is queued in the same database
        transaction as the state change, with an idempotency key.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from . import carc, responses, x12

TERMINAL = {"closed", "written_off", "corrected"}
DEFAULT_FILING_DAYS = 365      # Medicare: 12 months from the date of service; commercial payers set their own


class RcmError(ValueError):
    pass


class UsClaims:
    def __init__(self, path: Path):
        self.root = Path(path).parent      # the workspace: its customer configuration lives beside the claims
        self.lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
        self.db.execute("CREATE TABLE IF NOT EXISTS us_claims (id TEXT PRIMARY KEY, created REAL, state TEXT, pcn TEXT, body TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS us_events (id TEXT PRIMARY KEY, claim TEXT, at REAL, kind TEXT, actor TEXT, body TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS us_files (id TEXT PRIMARY KEY, claim TEXT, at REAL, direction TEXT, kind TEXT, text TEXT)")
        self.db.execute("""CREATE TABLE IF NOT EXISTS us_outbox (id TEXT PRIMARY KEY, claim TEXT, kind TEXT, payload TEXT, status TEXT,
                           attempts INTEGER, next_at REAL, last_error TEXT, created REAL, done_at REAL)""")
        self.db.execute("CREATE TABLE IF NOT EXISTS us_seq (name TEXT PRIMARY KEY, value INTEGER)")
        self.db.execute("CREATE TABLE IF NOT EXISTS us_inbound (sha256 TEXT PRIMARY KEY, at REAL, type TEXT, result TEXT)")
        self.db.commit()

    def now(self) -> float:
        return time.time()

    # -------------------------------------------------------------- storage
    def _save(self, c: dict) -> None:
        c = {k: v for k, v in c.items() if k not in ("events", "files", "timely_filing", "work")}
        self.db.execute("INSERT INTO us_claims VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET state=excluded.state, body=excluded.body",
                        (c["id"], c["created"], c["state"], c["patient_control_number"], json.dumps(c)))

    def _event(self, cid: str, kind: str, actor: str, body: dict) -> None:
        self.db.execute("INSERT INTO us_events VALUES (?,?,?,?,?,?)",
                        (f"ue-{uuid.uuid4().hex[:12]}", cid, self.now(), kind, actor, json.dumps(body, default=str)))

    def _file(self, cid: str, direction: str, kind: str, text: str) -> str:
        fid = f"uf-{uuid.uuid4().hex[:12]}"
        self.db.execute("INSERT INTO us_files VALUES (?,?,?,?,?,?)", (fid, cid, self.now(), direction, kind, text))
        return fid

    def _seq(self, name: str) -> int:
        r = self.db.execute("SELECT value FROM us_seq WHERE name=?", (name,)).fetchone()
        v = (r[0] if r else 0) + 1
        self.db.execute("INSERT INTO us_seq VALUES (?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (name, v))
        return v

    def get(self, cid: str) -> dict:
        r = self.db.execute("SELECT body FROM us_claims WHERE id=?", (cid,)).fetchone()
        if not r:
            raise LookupError(f"no claim {cid}")
        c = json.loads(r[0])
        c["events"] = [{"at": a, "kind": k, "actor": ac, **json.loads(b)} for a, k, ac, b in
                       self.db.execute("SELECT at, kind, actor, body FROM us_events WHERE claim=? ORDER BY at", (cid,)).fetchall()]
        c["files"] = [{"id": i, "at": a, "direction": d, "kind": k} for i, a, d, k in
                      self.db.execute("SELECT id, at, direction, kind FROM us_files WHERE claim=? ORDER BY at", (cid,)).fetchall()]
        c["timely_filing"] = self.timely(c)
        c["work"] = self.work_items(c)
        return c

    def file_text(self, fid: str) -> str:
        r = self.db.execute("SELECT text FROM us_files WHERE id=?", (fid,)).fetchone()
        if not r:
            raise LookupError(f"no file {fid}")
        return r[0]

    def by_pcn(self, pcn: str) -> dict | None:
        r = self.db.execute("SELECT id FROM us_claims WHERE pcn=? ORDER BY created DESC", (pcn,)).fetchone()
        return self.get(r[0]) if r else None

    def list(self) -> list[dict]:
        out = []
        for (b,) in self.db.execute("SELECT body FROM us_claims ORDER BY created DESC LIMIT 500").fetchall():
            c = json.loads(b)
            out.append({k: c.get(k) for k in ("id", "created", "state", "patient_control_number", "encounter_id", "service_date",
                                               "total_charge", "paid", "patient_responsibility", "frequency", "replaces")}
                       | {"write_off_requested": bool(c.get("write_off_request")),
                          "payer": (c.get("payer") or {}).get("name"),
                          "patient": " ".join(filter(None, [(c.get("subscriber") or {}).get("first"), (c.get("subscriber") or {}).get("last")])),
                          "timely_filing": self.timely(c), "denial_categories": sorted({a["category"] for a in c.get("adjustments_explained") or []
                                                                                        if a["needs_work"]})})
        return out

    # -------------------------------------------------------------- create
    def _masters(self, c: dict) -> None:
        """Check the claim against the provider and payer masters in force on its date of service (customer_config), and
        keep the record versions used. With no master set up, nothing changes. An unknown billing NPI or payer id is an
        issue: the claim stays `incomplete` until it is fixed or the master is updated."""
        from .. import customer_config
        m = customer_config.for_us_claim(self.root, c)
        c["issues"] = list(c.get("issues") or []) + m["issues"]
        if m["snapshot"]:
            c["customer_config"] = {**m["snapshot"], "payer": m["payer"], "provider": m["provider"]}
        else:
            c.pop("customer_config", None)
        if c.get("filing_limit_source") != "claim":
            if m["filing_limit_days"]:
                c["filing_limit_days"], c["filing_limit_source"] = int(m["filing_limit_days"]), m["payer"]
            else:
                c["filing_limit_days"], c["filing_limit_source"] = DEFAULT_FILING_DAYS, "default"

    def create(self, actor: str, data: dict, encounter_claim: dict | None = None, audit: dict | None = None,
               masters: bool = True) -> dict:
        """data: billing_provider, subscriber, payer, service_date, place_of_service, lines[{code, charge, units, modifiers,
        pointers}], optional diagnoses (else taken from the coded encounter). Nothing is invented: missing data is listed.
        `masters=False` is for the showcase's fictional claims only."""
        c = {**data}
        if encounter_claim:
            c.setdefault("diagnoses", [d["code"] for d in encounter_claim.get("icd10", [])][:12])
            c["encounter_id"] = encounter_claim.get("encounter_id")
            if not c.get("lines") and encounter_claim.get("em") and data.get("em_charge"):
                c["lines"] = [{"code": encounter_claim["em"]["code"], "charge": float(data["em_charge"]), "units": 1,
                               "pointers": list(range(1, min(4, len(c["diagnoses"])) + 1))}]
        c.setdefault("frequency", "1")
        with self.lock:
            c["id"] = f"us-{uuid.uuid4().hex[:10]}"
            c["patient_control_number"] = c.get("patient_control_number") or f"CI{self._seq('pcn'):08d}"
            c["created"] = self.now()
            c["created_by"] = actor
            c["total_charge"] = round(sum(float(l.get("charge") or 0) for l in c.get("lines") or []), 2)
            c["issues"] = x12.validate(c)
            c["filing_limit_source"] = "claim" if c.get("filing_limit_days") else "default"
            c["filing_limit_days"] = int(c.get("filing_limit_days") or DEFAULT_FILING_DAYS)
            if masters:
                self._masters(c)
            c["state"] = "ready" if not c["issues"] else "incomplete"
            if audit:
                c["audit"] = audit
            self._save(c)
            self._event(c["id"], "ClaimCreated", actor, {"issues": c["issues"], "encounter_id": c.get("encounter_id")})
            self.db.commit()
        return self.get(c["id"])

    def update(self, cid: str, actor: str, changes: dict) -> dict:
        c = self.get(cid)
        if c["state"] not in ("incomplete", "ready", "rejected_999", "rejected_277"):
            raise RcmError(f"a {c['state']} claim cannot be edited; send a corrected claim instead")
        for k in ("billing_provider", "subscriber", "payer", "service_date", "place_of_service", "lines", "diagnoses",
                  "claim_filing_code", "filing_limit_days"):
            if k in changes:
                c[k] = changes[k]
        c["total_charge"] = round(sum(float(l.get("charge") or 0) for l in c.get("lines") or []), 2)
        c["issues"] = x12.validate(c)
        if "filing_limit_days" in changes:
            c["filing_limit_source"] = "claim"
        self._masters(c)
        if c["state"] in ("incomplete", "ready"):
            c["state"] = "ready" if not c["issues"] else "incomplete"
        with self.lock:
            self._save(c); self._event(cid, "ClaimEdited", actor, {"fields": sorted(changes), "issues": c["issues"]}); self.db.commit()
        return self.get(cid)

    # -------------------------------------------------------------- submit
    def submit(self, cid: str, actor: str, test: bool = True) -> dict:
        c = self.get(cid)
        if c["state"] not in ("ready", "rejected_999", "rejected_277"):
            raise RcmError(f"only a ready or rejected claim can be submitted (this one is {c['state']})")
        issues = x12.validate(c)
        if issues:
            raise RcmError("fix these first: " + "; ".join(issues))
        if c["timely_filing"]["status"] == "expired":
            raise RcmError("the filing limit for this date of service has passed; a write-off or proof of timely filing is needed")
        with self.lock:
            control = self._seq("isa")
            text = x12.build(c, control, test=test)
            fid = self._file(cid, "out", "837P", text)
            digest = hashlib.sha256(text.encode()).hexdigest()
            key = f"{cid}:837:{digest[:16]}"
            sub = {"n": len(c.get("submissions") or []) + 1, "control": control, "file": fid, "sha256": digest, "at": self.now(), "by": actor}
            c["submissions"] = (c.get("submissions") or []) + [sub]
            if c.get("audit") is not None:
                c["audit"] = {**c["audit"], "submitted_file_sha256": digest,
                              "bundle_sha256": hashlib.sha256(json.dumps({**c["audit"], "file": digest}, sort_keys=True).encode()).hexdigest()}
            c["state"] = "submitted"
            self._save(c)
            self._event(cid, "Submitted", actor, {"control": control, "sha256": digest})
            self.db.execute("INSERT OR IGNORE INTO us_outbox VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (key, cid, "837P", json.dumps({"file": fid, "control": control}), "queued", 0, self.now(), None, self.now(), None))
            self.db.commit()
        return self.get(cid)

    def outbox(self, status: str | None = None) -> list[dict]:
        q = "SELECT id, claim, kind, payload, status, attempts, next_at, last_error, created, done_at FROM us_outbox"
        keys = ("id", "claim", "kind", "payload", "status", "attempts", "next_at", "last_error", "created", "done_at")
        return [{**dict(zip(keys, r)), "payload": json.loads(r[3])} for r in
                self.db.execute(q + (" WHERE status=?" if status else "") + " ORDER BY created", (status,) if status else ()).fetchall()]

    def dispatch(self, adapter, max_attempts: int = 5, ehr=None) -> dict:
        """adapter.send(text) -> list of response texts (may be empty: answers come later through `receive`).
        TimeoutError = outcome unknown (a person checks before any resend); other errors are retried with backoff."""
        done = {"sent": 0, "retry": 0, "failed": 0, "unknown": 0, "skipped": 0}
        for m in self.outbox("queued"):
            if m["next_at"] > self.now():
                continue
            use = adapter if m["kind"] == "837P" else ehr if m["kind"] == "ehr_fhir" else None
            if use is None:
                done["skipped"] += 1
                continue
            text = self.file_text(m["payload"]["file"])
            try:
                answers = use.send(text) or []
                status, err = "sent", None
            except TimeoutError as e:
                answers, status, err = [], "unknown", f"no answer: {e}"
            except Exception as e:
                answers, status, err = [], ("failed" if m["attempts"] + 1 >= max_attempts else "queued"), f"{type(e).__name__}: {str(e)[:200]}"
            with self.lock:
                self.db.execute("UPDATE us_outbox SET status=?, attempts=attempts+1, next_at=?, last_error=?, done_at=? WHERE id=?",
                                (status, self.now() + min(3600, 30 * 2 ** m["attempts"]), err, self.now() if status == "sent" else None, m["id"]))
                self._event(m["claim"], {"sent": "SentToClearinghouse", "unknown": "SendOutcomeUnknown", "failed": "SendFailed"}
                            .get(status, "SendRetry"), "system", {"message": m["id"], "error": err})
                self.db.commit()
            for a in answers if m["kind"] == "837P" else []:
                self.receive(a, "clearinghouse")
            done["sent" if status == "sent" else "retry" if status == "queued" else status] += 1
        return done

    def resolve_send(self, mid: str, actor: str, outcome: str, note: str) -> dict:
        if outcome not in ("sent", "requeue", "cancelled") or not note.strip():
            raise RcmError("give an outcome (sent, requeue, cancelled) and what you checked")
        r = self.db.execute("SELECT claim, status FROM us_outbox WHERE id=?", (mid,)).fetchone()
        if not r or r[1] not in ("unknown", "failed"):
            raise RcmError("only an unknown or failed submission needs resolving")
        with self.lock:
            self.db.execute("UPDATE us_outbox SET status=?, next_at=? WHERE id=?", ("queued" if outcome == "requeue" else outcome, self.now(), mid))
            self._event(r[0], "SendResolved", actor, {"message": mid, "outcome": outcome, "note": note})
            self.db.commit()
        return next(m for m in self.outbox() if m["id"] == mid)

    # -------------------------------------------------------------- responses
    def receive(self, text: str, actor: str) -> dict:
        """Apply a 999, 277CA or 835 to the claims it answers. Unmatched records are returned, never guessed.
        Replay-safe: the same file received twice is applied once (an 835 counted twice would double the payment);
        the second call returns the first result with duplicate=True."""
        digest = hashlib.sha256(text.strip().encode()).hexdigest()
        seen = self.db.execute("SELECT result FROM us_inbound WHERE sha256=?", (digest,)).fetchone()
        if seen:
            return {**json.loads(seen[0]), "duplicate": True}
        out = self._receive(text, actor)
        if out["applied"]:
            with self.lock:
                self.db.execute("INSERT OR IGNORE INTO us_inbound VALUES (?,?,?,?)", (digest, self.now(), out["type"], json.dumps(out)))
                self.db.commit()
        return out

    def _receive(self, text: str, actor: str) -> dict:
        doc = responses.parse(text)
        applied, unmatched = [], []
        if doc["type"] == "999":
            gs = next((s[2] for s in x12.segments(text) if s[0] == "AK1"), None)
            target = None
            for (b,) in self.db.execute("SELECT body FROM us_claims WHERE state IN ('submitted')").fetchall():
                c = json.loads(b)
                if gs and str((c.get("submissions") or [{}])[-1].get("control")) == str(int(gs)):
                    target = c
            if not target:
                return {"type": "999", "applied": [], "unmatched": [{"group_control": gs}]}
            c = self.get(target["id"])
            c["state"] = "accepted" if doc["accepted"] else "rejected_999"
            c["last_999"] = {"status": doc["status"], "errors": [e for s in doc["sets"] for e in s["errors"]]}
            self._apply(c, "Ack999", actor, text, "999", {"status": doc["status"]})
            applied.append(c["id"])
        elif doc["type"] == "277CA":
            for r in doc["claims"]:
                c = self.by_pcn(r["pcn"])
                if not c:
                    unmatched.append({"pcn": r["pcn"]})
                    continue
                c["state"] = "acknowledged" if r["accepted"] else "rejected_277"
                c["payer_claim_number"] = r["payer_claim_number"] or c.get("payer_claim_number")
                c["last_277"] = r["statuses"]
                self._apply(c, "Ack277CA", actor, text, "277CA", {"accepted": r["accepted"], "statuses": r["statuses"]})
                applied.append(c["id"])
        else:
            for r in doc["claims"]:
                c = self.by_pcn(r["pcn"])
                if not c:
                    unmatched.append({"pcn": r["pcn"], "paid": r["paid"]})
                    continue
                adj = r["adjustments"] + [a for ln in r["lines"] for a in ln["adjustments"]]
                c["remittance"] = {**r, "trace": doc["trace"], "paid_on": doc["paid_on"]}
                c["paid"] = round(float(c.get("paid") or 0) + r["paid"], 2) if r["status"] != "22" else round(float(c.get("paid") or 0) - abs(r["paid"]), 2)
                c["patient_responsibility"] = r["patient_responsibility"]
                c["adjustments_explained"] = [{**carc.explain(a["group"], a["reason"]), "amount": a["amount"]} for a in adj]
                c["payer_claim_number"] = r["payer_claim_number"] or c.get("payer_claim_number")
                work = [a for a in c["adjustments_explained"] if a["needs_work"] and a["category"] != "patient"]
                if r["status"] == "4" or (r["paid"] == 0 and work):
                    c["state"] = "denied"
                elif work:
                    c["state"] = "partially_paid"
                else:
                    c["state"] = "paid"
                self._apply(c, "Remittance835", actor, text, "835", {"paid": r["paid"], "status": r["status_text"],
                                                                     "adjustments": [f"{a['group']}-{a['reason']}" for a in adj]})
                applied.append(c["id"])
        return {"type": doc["type"], "applied": applied, "unmatched": unmatched}

    def _apply(self, c: dict, kind: str, actor: str, text: str, fkind: str, body: dict) -> None:
        with self.lock:
            self._file(c["id"], "in", fkind, text)
            self._save(c)
            self._event(c["id"], kind, actor, body)
            self.db.commit()

    # -------------------------------------------------------------- denial work
    def work_items(self, c: dict) -> list[dict]:
        if c["state"] not in ("denied", "partially_paid", "paid", "rejected_999", "rejected_277"):
            return []
        if c["state"] == "rejected_999":
            return [{"category": "file", "action": "Fix the file errors and resubmit", "detail": c.get("last_999")}]
        if c["state"] == "rejected_277":
            return [{"category": "front_end", "action": "Fix the claim data the payer rejected and resubmit", "detail": c.get("last_277")}]
        seen, out = set(), []
        for a in c.get("adjustments_explained") or []:
            if a["needs_work"] and a["category"] not in seen:
                seen.add(a["category"])
                out.append({"category": a["category"], "action": a["action"], "reason": f"{a['group']}-{a['reason']}", "text": a["text"]})
        return out

    def corrected_claim(self, cid: str, actor: str, changes: dict, reason: str) -> dict:
        """A replacement claim (frequency 7) that points at the payer's claim number; the original closes as 'corrected'."""
        c = self.get(cid)
        if c["state"] not in ("denied", "partially_paid", "paid"):
            raise RcmError("a corrected claim replaces a claim the payer has already processed")
        if not c.get("payer_claim_number"):
            raise RcmError("the payer's claim number is needed for a replacement claim")
        if not reason.strip():
            raise RcmError("say what was corrected")
        base = {k: c[k] for k in ("billing_provider", "subscriber", "payer", "service_date", "place_of_service", "lines",
                                  "diagnoses", "claim_filing_code", "filing_limit_days", "encounter_id") if k in c}
        new = self.create(actor, {**base, **changes, "frequency": "7", "original_payer_claim_number": c["payer_claim_number"],
                                  "patient_control_number": None, "replaces": cid, "correction_reason": reason},
                          audit=c.get("audit"))
        c["state"] = "corrected"
        c["replaced_by"] = new["id"]
        with self.lock:
            self._save(c); self._event(cid, "Corrected", actor, {"replaced_by": new["id"], "reason": reason}); self.db.commit()
        return new

    def appeal_packet(self, cid: str, evidence: list[dict] | None = None) -> dict:
        c = self.get(cid)
        if c["state"] not in ("denied", "partially_paid", "appealed"):
            raise RcmError("an appeal follows a denial or a partial payment")
        adj = [a for a in c.get("adjustments_explained") or [] if a["needs_work"] and a["category"] != "patient"]
        sub = c["subscriber"]
        lines = [f"Request for reconsideration: claim {c['patient_control_number']} (payer claim {c.get('payer_claim_number') or '-'})",
                 f"Patient: {sub.get('first')} {sub.get('last')}, member {sub.get('member_id')}    Date of service: {c['service_date']}",
                 f"Provider: {c['billing_provider']['name']} (NPI {c['billing_provider']['npi']})", "",
                 "Adjustments we ask you to reconsider:"]
        lines += [f"  {a['group']}-{a['reason']} ({a['text']}): {a['amount']:,.2f}" for a in adj]
        lines += ["", "Diagnoses billed: " + ", ".join(c.get("diagnoses") or []),
                  "Services billed: " + ", ".join(f"{l['code']}{('-' + '-'.join(l['modifiers'])) if l.get('modifiers') else ''}"
                                                   for l in c.get("lines") or [])]
        if evidence:
            lines += ["", "Supporting documentation from the medical record:"]
            lines += [f"  {e.get('code', '')}: \"{str(e.get('text', ''))[:300]}\"" for e in evidence]
        lines += ["", "The complete medical record for this date of service is attached.", ""]
        return {"text": "\n".join(lines), "adjustments": adj}

    def appeal(self, cid: str, actor: str, packet_text: str) -> dict:
        c = self.get(cid)
        if c["state"] not in ("denied", "partially_paid"):
            raise RcmError("an appeal follows a denial or a partial payment")
        c["state"] = "appealed"
        c["appeal"] = {"text": packet_text, "by": actor, "at": self.now()}
        with self.lock:
            self._save(c); self._file(cid, "out", "appeal", packet_text); self._event(cid, "Appealed", actor, {}); self.db.commit()
        return self.get(cid)

    def close(self, cid: str, actor: str, outcome: str, note: str) -> dict:
        """outcome 'closed': nothing more to collect; one person does it.
        outcome 'written_off': records a request only. The claim is written off when a different person approves it
        (approve_write_off); the approver is whoever makes that call, never a name typed by the requester."""
        c = self.get(cid)
        if c["state"] in TERMINAL:
            raise RcmError(f"the claim is already {c['state']}")
        if outcome not in ("closed", "written_off"):
            raise RcmError("outcome must be closed or written_off")
        if not note.strip():
            raise RcmError("write the reason")
        if c.get("write_off_request"):
            raise RcmError("a write-off is waiting for approval: approve or reject it first")
        if outcome == "written_off":
            if not (actor or "").strip():
                raise RcmError("a write-off request needs a named person")
            c["write_off_request"] = {"note": note, "by": actor, "at": self.now(), "state": c["state"]}
            with self.lock:
                self._save(c); self._event(cid, "WriteOffRequested", actor, {"note": note}); self.db.commit()
            return self.get(cid)
        c["state"] = outcome
        c["closure"] = {"outcome": outcome, "note": note, "by": actor, "approver": None, "at": self.now()}
        with self.lock:
            self._save(c); self._event(cid, "Closed", actor, {"outcome": outcome, "note": note, "approver": None}); self.db.commit()
        return self.get(cid)

    def approve_write_off(self, cid: str, actor: str) -> dict:
        """Write the claim off. Only a person other than the one who asked can do this."""
        c = self.get(cid)
        req = c.get("write_off_request")
        if not req:
            raise RcmError("no write-off is waiting for approval")
        if c["state"] in TERMINAL:
            raise RcmError(f"the claim is already {c['state']}")
        if c["state"] != req.get("state", c["state"]):
            raise RcmError(f"the claim has changed since the request (it was {req['state']}, it is now {c['state']}): "
                           "reject the request and ask again if a write-off is still right")
        if not (actor or "").strip():
            raise RcmError("an approval needs a named person")
        if actor.strip().lower() == str(req["by"]).strip().lower():
            raise RcmError("the person who asked for a write-off cannot approve it")
        c.pop("write_off_request")
        c["state"] = "written_off"
        c["closure"] = {"outcome": "written_off", "note": req["note"], "by": req["by"], "requested_at": req["at"],
                        "approver": actor, "at": self.now()}
        with self.lock:
            self._save(c)
            self._event(cid, "Closed", actor, {"outcome": "written_off", "note": req["note"], "requested_by": req["by"],
                                               "approver": actor})
            self.db.commit()
        return self.get(cid)

    def reject_write_off(self, cid: str, actor: str, reason: str) -> dict:
        """Turn a write-off request down, or withdraw it. The claim stays as it was."""
        c = self.get(cid)
        req = c.get("write_off_request")
        if not req:
            raise RcmError("no write-off is waiting for approval")
        if not reason.strip():
            raise RcmError("write the reason")
        c.pop("write_off_request")
        with self.lock:
            self._save(c)
            self._event(cid, "WriteOffRejected", actor, {"reason": reason, "requested_by": req["by"]})
            self.db.commit()
        return self.get(cid)

    # -------------------------------------------------------------- EHR write-back
    def writeback(self, cid: str, actor: str) -> dict:
        """Queue a FHIR transaction Bundle for the EHR, in the same transaction as the event. It goes out through the EHR
        adapter (EHR_FHIR_URL) when one is configured, and waits in the outbox until then."""
        from . import fhir
        c = self.get(cid)
        if c["state"] in ("incomplete",):
            raise RcmError("complete the claim before writing it back to the EHR")
        b = fhir.bundle(c)
        digest = hashlib.sha256(json.dumps(b, sort_keys=True).encode()).hexdigest()
        key = f"{cid}:fhir:{digest[:16]}"
        with self.lock:
            fid = self._file(cid, "out", "FHIR", json.dumps(b, indent=1))
            self.db.execute("INSERT OR IGNORE INTO us_outbox VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (key, cid, "ehr_fhir", json.dumps({"file": fid}), "queued", 0, self.now(), None, self.now(), None))
            self._event(cid, "QueuedForEhr", actor, {"sha256": digest})
            self.db.commit()
        return self.get(cid)

    # -------------------------------------------------------------- eligibility and claim status
    def check_eligibility(self, actor: str, provider: dict, subscriber: dict, payer: dict, on: str | None = None,
                          scenario: str = "active", claim_id: str | None = None) -> dict:
        """Ask the payer (through the sandbox until a clearinghouse is connected) whether the member is covered."""
        from . import inquiry
        with self.lock:
            control = self._seq("isa")
            self.db.commit()
        req = inquiry.build_270(provider, subscriber, payer, control, on=on)
        resp = inquiry.sandbox_271(req, scenario, control + 500000)
        result = {**inquiry.parse_271(resp), "checked_at": self.now(), "on": on or dt.date.today().isoformat(),
                  "source": "sandbox"}
        if claim_id:
            c = self.get(claim_id)
            c["eligibility"] = result
            with self.lock:
                self._file(claim_id, "out", "270", req); self._file(claim_id, "in", "271", resp); self._save(c)
                self._event(claim_id, "EligibilityChecked", actor, {"status": result["status"], "plan": result["plan"]})
                self.db.commit()
        return {**result, "request": req, "response": resp}

    def silent(self, days: int = 30) -> list[dict]:
        """Claims sent more than `days` ago with no 835 yet: candidates for a status inquiry."""
        out = []
        for (b,) in self.db.execute("SELECT body FROM us_claims WHERE state IN ('submitted','accepted','acknowledged')").fetchall():
            c = json.loads(b)
            sent = (c.get("submissions") or [{}])[-1].get("at")
            if sent and (self.now() - sent) / 86400 >= days:
                out.append({"id": c["id"], "pcn": c["patient_control_number"], "days": int((self.now() - sent) / 86400),
                            "state": c["state"], "total_charge": c.get("total_charge")})
        return out

    def status_inquiry(self, cid: str, actor: str, scenario: str = "pending") -> dict:
        from . import inquiry
        c = self.get(cid)
        if not c.get("submissions"):
            raise RcmError("the claim has not been sent yet")
        with self.lock:
            control = self._seq("isa")
            self.db.commit()
        req = inquiry.build_276(c, control)
        resp = inquiry.sandbox_277(req, scenario, control + 500000)
        r = inquiry.parse_277(resp)
        st = (r["claims"][0]["statuses"] if r["claims"] else [])
        c["last_status"] = {"statuses": st, "at": self.now(), "source": "sandbox"}
        with self.lock:
            self._file(cid, "out", "276", req); self._file(cid, "in", "277", resp); self._save(c)
            self._event(cid, "StatusChecked", actor, {"status": [f"{x['category']}:{x['status']}" for x in st]})
            self.db.commit()
        return self.get(cid)

    # -------------------------------------------------------------- deadlines and measures
    def timely(self, c: dict) -> dict:
        try:
            dos = dt.date.fromisoformat(str(c.get("service_date"))[:10])
        except (TypeError, ValueError):
            return {"status": "unknown", "days_left": None}
        limit = int(c.get("filing_limit_days") or DEFAULT_FILING_DAYS)
        today = dt.date.fromtimestamp(self.now())
        left = (dos + dt.timedelta(days=limit) - today).days
        filed = bool(c.get("submissions"))
        status = "filed" if filed and c["state"] not in ("rejected_999", "rejected_277", "incomplete", "ready") else \
            "expired" if left < 0 else "at_risk" if left <= 30 else "ok"
        return {"status": status, "days_left": left, "limit_days": limit, "deadline": (dos + dt.timedelta(days=limit)).isoformat()}

    def metrics(self) -> dict:
        rows = [json.loads(b) for (b,) in self.db.execute("SELECT body FROM us_claims").fetchall()]
        submitted = [c for c in rows if c.get("submissions")]
        first_pass = [c for c in submitted if len(c["submissions"]) == 1 and c["state"] not in ("rejected_999", "rejected_277")
                      and c.get("frequency", "1") == "1"]
        adjudicated = [c for c in rows if c.get("remittance")]
        denied = [c for c in adjudicated if c["state"] in ("denied",) or (c.get("replaced_by") and any(
            a["needs_work"] for a in c.get("adjustments_explained") or []))]
        billed = sum(float(c.get("total_charge") or 0) for c in adjudicated)
        paid = sum(float(c.get("paid") or 0) for c in adjudicated)
        days = []
        for c in adjudicated:
            evs = [e for e in self.db.execute("SELECT at, kind FROM us_events WHERE claim=? ORDER BY at", (c["id"],)).fetchall()]
            s = next((a for a, k in evs if k == "Submitted"), None)
            p = next((a for a, k in evs if k == "Remittance835"), None)
            if s and p:
                days.append((p - s) / 86400)
        cats: dict[str, float] = {}
        for c in adjudicated:
            for a in c.get("adjustments_explained") or []:
                if a["needs_work"]:
                    cats[a["category"]] = round(cats.get(a["category"], 0) + a["amount"], 2)
        ar = {"0-30": 0.0, "31-60": 0.0, "61-90": 0.0, "90+": 0.0}
        today = dt.date.fromtimestamp(self.now())
        for c in rows:
            if c["state"] in ("submitted", "accepted", "acknowledged", "appealed"):
                age = (today - dt.date.fromisoformat(str(c["service_date"])[:10])).days
                b = "0-30" if age <= 30 else "31-60" if age <= 60 else "61-90" if age <= 90 else "90+"
                ar[b] = round(ar[b] + float(c.get("total_charge") or 0), 2)
        pct = lambda a, b: round(100 * a / b, 1) if b else None
        return {"claims": len(rows), "submitted": len(submitted),
                "clean_claim_rate_pct": pct(len(first_pass), len([c for c in submitted if c.get("frequency", "1") == "1"])),
                "denial_rate_pct": pct(len(denied), len(adjudicated)), "adjudicated": len(adjudicated),
                "billed_adjudicated": round(billed, 2), "paid": round(paid, 2), "collection_pct": pct(paid, billed),
                "days_to_payment_median": round(sorted(days)[len(days) // 2], 1) if days else None,
                "open_ar_by_age": ar, "denied_amount_by_category": cats,
                "timely_filing_at_risk": sum(1 for c in rows if self.timely(c)["status"] == "at_risk"),
                "note": "Measures of this workspace's own claims, synthetic sandbox claims included; not payer benchmarks."}
