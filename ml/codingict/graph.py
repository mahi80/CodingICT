"""Workspace: model registry, saved flows and LangGraph execution with human review.

* Models live in   artifacts/models/<name>/   (written by `python -m codingict.train`).
* Flows live in    artifacts/flows/<id>.json  (written by the drag-and-drop editor).
* Every encounter is a LangGraph thread (thread_id = encounter id), checkpointed
  to SQLite, so a claim paused at a `review.human` node survives API restarts.
  A coder's answer resumes the thread with `Command(resume=...)`.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from langgraph.types import Command

from .codes import EM_LEVELS
from .db import DB, DEFAULT_TENANT
from .flow import Ctx, FlowError, compile_flow, default_flows, flow_node, validate_flow
from . import ladder, logsafe
from .pipeline import CodingPipeline, specialty_of

_SLUG = re.compile(r"[^a-z0-9-]+")
_ICD_FORMAT = re.compile(r"^[A-Z][0-9][0-9A-Z](\.[0-9A-Z]{1,4})?$")
_QUEUE_FORMAT = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
_REVIEW_ACTIONS = {"approve", "edit", "reject", "escalate", "return"}
UNSET = object()  # "field not sent" sentinel, distinct from an explicit null (which clears the E/M)
logger = logging.getLogger("codingict.notes")


def slug(s: str) -> str:
    return _SLUG.sub("-", s.lower()).strip("-")[:60] or f"flow-{uuid.uuid4().hex[:6]}"


class Workspace:
    def __init__(self, root: Path, default_model: str = "synthetic-v1", db_url: str | None = None,
                 db_schema: str | None = None, tenant: str | None = None):
        self.root = Path(root)
        self.tenant = tenant or DEFAULT_TENANT
        self.models_dir = self.root / "models"
        self.flows_dir = self.root / "flows"
        self.feedback_path = self.root / "feedback.jsonl"
        self.default_model = default_model
        self.flows_dir.mkdir(parents=True, exist_ok=True)
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._pipes: dict[str, CodingPipeline] = {}
        self._graphs: dict[str, tuple[float, Any]] = {}
        # SQLite file by default; PostgreSQL when DATABASE_URL is set (see db.py).
        self.conn = DB(self.root / "workflow.sqlite", db_url, db_schema, tenant=self.tenant)
        self._review_locks = [threading.Lock() for _ in range(64)]  # one reviewer at a time per encounter
        self.conn.execute("""CREATE TABLE IF NOT EXISTS encounters (
            id TEXT NOT NULL, created DOUBLE PRECISION, flow_id TEXT, specialty TEXT, status TEXT,
            decision TEXT, router_score DOUBLE PRECISION, n_codes INTEGER, queue TEXT, preview TEXT,
            tenant_id TEXT NOT NULL DEFAULT 'default', PRIMARY KEY (tenant_id, id))""")
        # Append-only decision log (blueprint EventEnvelope): what happened, who did it, under which versions.
        self.conn.execute("""CREATE TABLE IF NOT EXISTS events (
            event_id TEXT PRIMARY KEY, encounter_id TEXT, event_type TEXT, occurred_at DOUBLE PRECISION,
            producer TEXT, actor TEXT, payload TEXT, versions TEXT, tenant_id TEXT NOT NULL DEFAULT 'default')""")
        self.conn.execute("CREATE INDEX IF NOT EXISTS events_enc ON events(encounter_id, occurred_at)")
        self._ensure_tenant_columns()
        self.conn.commit()
        self.conn.enable_rls(["encounters", "events"])
        self.saver = self.conn.checkpointer()
        # Seed each built-in flow once (new ones appear after an upgrade; ones a user deleted stay deleted).
        seeded_path = self.flows_dir / ".seeded"
        seeded = set(json.loads(seeded_path.read_text())) if seeded_path.exists() else \
            {p.stem for p in self.flows_dir.glob("*.json")}
        for f in default_flows("champion"):
            if f["id"] not in seeded and not self._flow_path(f["id"]).exists():
                self.save_flow(f)
            seeded.add(f["id"])
        seeded_path.write_text(json.dumps(sorted(seeded)))

    def _ensure_tenant_columns(self) -> None:
        """Older tables predate tenant_id; migrate them in place and add the lookup index."""
        if self.conn.kind == "sqlite":
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(encounters)").fetchall()}
            if "tenant_id" not in cols:
                self.conn.execute("ALTER TABLE encounters ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'")
            cols = {r[1] for r in self.conn.execute("PRAGMA table_info(events)").fetchall()}
            if "tenant_id" not in cols:
                self.conn.execute("ALTER TABLE events ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'")
        else:
            self.conn.execute("ALTER TABLE encounters ADD COLUMN IF NOT EXISTS tenant_id TEXT NOT NULL DEFAULT 'default'")
            self.conn.execute("ALTER TABLE events ADD COLUMN IF NOT EXISTS tenant_id TEXT NOT NULL DEFAULT 'default'")
        self.conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS encounters_tenant_id_id ON encounters(tenant_id, id)")

    # ------------------------------------------------------------------ models
    def models(self) -> list[dict]:
        out = []
        for d in sorted(self.models_dir.iterdir()) if self.models_dir.exists() else []:
            if d.name.startswith("."):
                continue  # staging / backup directories from in-progress training runs
            if (d / "model" / "pipeline.json").exists():
                rep = json.loads((d / "report.json").read_text()) if (d / "report.json").exists() else {}
                out.append({"name": d.name, "dataset": rep.get("dataset"),
                            "claim_accuracy": rep.get("pipeline_claim_accuracy"),
                            "automation_rate": (rep.get("routing") or {}).get("automation_rate"),
                            "auto_accuracy": (rep.get("routing") or {}).get("auto_accuracy"),
                            "trained_at": (d / "model" / "pipeline.json").stat().st_mtime,
                            "champion": d.name == self.champion(),
                            "router_model": ((rep.get("automl") or {}).get("router") or {}).get("selected"),
                            "rl": ((rep.get("automl") or {}).get("rl") or {}).get("decision")})
        return out

    def model_dir(self, name: str | None) -> Path:
        name = self.resolve(name)
        d = self.models_dir / name
        if not (d / "model" / "pipeline.json").exists():
            raise FileNotFoundError(f"Model '{name}' not found. Train it first: python -m codingict.train --out {d}")
        return d

    @property
    def champion_path(self) -> Path:
        return self.root / "champion.json"

    def champion(self) -> str:
        """The model version flows use when their model is 'champion' (moved by the RL promotion gate)."""
        if self.champion_path.exists():
            name = json.loads(self.champion_path.read_text()).get("model")
            if name and (self.models_dir / name / "model" / "pipeline.json").exists():
                return name
        return self.default_model

    def resolve(self, name: str | None) -> str:
        return self.champion() if name in (None, "", "champion") else name

    def pipeline(self, name: str | None = None) -> CodingPipeline:
        name = self.resolve(name)
        with self._lock:
            if name not in self._pipes:
                self._pipes[name] = CodingPipeline.load(self.model_dir(name) / "model")
            return self._pipes[name]

    def forget_model(self, name: str) -> None:
        with self._lock:
            self._pipes.pop(name, None)
            self._graphs.clear()

    # ------------------------------------------------------------------ flows
    def _flow_path(self, fid: str) -> Path:
        return self.flows_dir / f"{slug(fid)}.json"

    def flows(self) -> list[dict]:
        out = []
        for p in sorted(self.flows_dir.glob("*.json")):
            f = json.loads(p.read_text())
            out.append({"id": f["id"], "name": f.get("name", f["id"]), "description": f.get("description", ""),
                        "model": (f.get("settings") or {}).get("model"), "nodes": len(f.get("nodes", [])),
                        "updated": p.stat().st_mtime,
                        "valid": not [e for e in validate_flow(f) if e["level"] == "error"]})
        return out

    def get_flow(self, fid: str) -> dict:
        p = self._flow_path(fid)
        if not p.exists():
            raise FileNotFoundError(f"Flow '{fid}' not found")
        return json.loads(p.read_text())

    def save_flow(self, flow: dict) -> dict:
        flow = dict(flow)
        flow["id"] = slug(flow.get("id") or flow.get("name") or "")
        flow.setdefault("settings", {}).setdefault("model", "champion")
        self._flow_path(flow["id"]).write_text(json.dumps(flow, indent=2))
        with self._lock:
            self._graphs.pop(flow["id"], None)
        return {"flow": flow, "problems": validate_flow(flow)}

    def delete_flow(self, fid: str) -> None:
        self._flow_path(fid).unlink(missing_ok=True)
        with self._lock:
            self._graphs.pop(slug(fid), None)

    def graph(self, fid: str):
        p = self._flow_path(fid)
        mtime = p.stat().st_mtime if p.exists() else 0
        with self._lock:
            cached = self._graphs.get(fid)
            if cached and cached[0] == mtime and cached[2] == self.resolve(self._flow_model(fid)):
                return cached[1]
            flow = self.get_flow(fid)
            model = self.resolve(flow["settings"].get("model"))
            ctx = Ctx(self.pipeline(model), self.feedback_path, mtime)
            g = compile_flow(flow, ctx, self.saver)
            self._graphs[fid] = (mtime, g, model)
            return g

    def _flow_model(self, fid: str) -> str | None:
        try:
            return self.get_flow(fid)["settings"].get("model")
        except FileNotFoundError:
            return None

    def mermaid(self, fid: str) -> str:
        return self.graph(fid).get_graph().draw_mermaid()

    # ------------------------------------------------------------------ encounters
    def _cfg(self, eid: str) -> dict:
        thread = eid if self.tenant == DEFAULT_TENANT else f"{self.tenant}:{eid}"
        return {"configurable": {"thread_id": thread}}

    def _flow_of(self, eid: str) -> str | None:
        row = self.conn.execute("SELECT flow_id FROM encounters WHERE id=? AND tenant_id=?",
                                (eid, self.tenant)).fetchone()
        return row[0] if row else None

    def view(self, eid: str) -> dict | None:
        fid = self._flow_of(eid)
        if fid is None:
            return None
        snap = self.graph(fid).get_state(self._cfg(eid))
        if not snap.values:
            return None
        v = snap.values
        pending = [i.value for t in snap.tasks for i in (t.interrupts or [])]
        status = "pending_review" if pending else v.get("status")
        return {
            "encounter_id": eid, "flow_id": fid, "status": status,
            "waiting_on": list(dict.fromkeys(flow_node(n) for n in snap.next)),
            "pending": pending[0] if pending else None, "customer_config": v.get("customer_config") or None,
            "text": v.get("text"), "result": v.get("result"), "review": v.get("review"),
            "claim": v.get("claim"), "outputs": v.get("outputs"), "trace": v.get("trace", []),
        }

    def _index(self, eid: str, fid: str, created: float) -> dict:
        view = self.view_raw(eid, fid)
        r = view.get("result") or {}
        self.conn.execute(
            "INSERT INTO encounters (id, created, flow_id, specialty, status, decision, router_score, "
            "n_codes, queue, preview, tenant_id) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT (tenant_id, id) DO UPDATE SET "
            "created=excluded.created, flow_id=excluded.flow_id, specialty=excluded.specialty, "
            "status=excluded.status, decision=excluded.decision, router_score=excluded.router_score, "
            "n_codes=excluded.n_codes, queue=excluded.queue, preview=excluded.preview",
            (eid, created, fid, specialty_of(view.get("text") or ""), view["status"], r.get("decision"),
             r.get("router_score"), len((view.get("claim") or {}).get("icd10") or r.get("codes") or []),
             (view.get("pending") or {}).get("queue"), (view.get("text") or "")[:180], self.tenant))
        self.conn.commit()
        return self.view(eid)

    def view_raw(self, eid: str, fid: str) -> dict:
        snap = self.graph(fid).get_state(self._cfg(eid))
        v = snap.values
        pending = [i.value for t in snap.tasks for i in (t.interrupts or [])]
        return {"status": "pending_review" if pending else v.get("status"), "pending": pending[0] if pending else None,
                "text": v.get("text"), "result": v.get("result"), "claim": v.get("claim")}

    # ------------------------------------------------------------------ audit
    def _event(self, eid: str, event_type: str, payload: dict, actor: str | None = None,
               versions: dict | None = None) -> None:
        self.conn.execute(
            "INSERT INTO events (event_id, encounter_id, event_type, occurred_at, producer, actor, payload, "
            "versions, tenant_id) VALUES (?,?,?,?,?,?,?,?,?)",
            (f"evt-{uuid.uuid4().hex}", eid, event_type, time.time(), "codingict-api", actor,
             json.dumps(payload, default=str), json.dumps(versions or {}, default=str), self.tenant))
        self.conn.commit()

    def audit(self, eid: str) -> list[dict]:
        rows = self.conn.execute("SELECT event_id, event_type, occurred_at, producer, actor, payload, versions "
                                 "FROM events WHERE encounter_id=? AND tenant_id=? ORDER BY occurred_at",
                                 (eid, self.tenant)).fetchall()
        return [{"event_id": r[0], "event_type": r[1], "occurred_at": r[2], "producer": r[3], "actor": r[4],
                 "payload": json.loads(r[5]), "versions": json.loads(r[6])} for r in rows]

    def _log_outcome(self, eid: str, view: dict, actor: str | None) -> None:
        r = view.get("result") or {}
        prov = r.get("provenance") or {}
        if r:
            self._event(eid, "CodingValidationCompleted",
                        {"decision": r.get("decision"), "codes": [c["code"] for c in r.get("codes", [])],
                         "em": (r.get("em") or {}).get("code"), "router_score": r.get("router_score"),
                         "findings": r.get("validation", []), "reasons": r.get("reasons", [])}, actor, prov)
        if view["status"] == "pending_review":
            self._event(eid, "HumanReviewRequested", {"queue": (view.get("pending") or {}).get("queue")}, actor, prov)
        elif view["status"] == "finalized" and view.get("claim"):
            self._event(eid, "ClaimPrepared", {"claim": view["claim"],
                                               "webhook": ((view.get("outputs") or {}).get("webhook") or {}).get("state")},
                        actor, prov)
        elif view["status"] == "query_sent":
            self._event(eid, "ProviderQueryRequested", {"note": (view.get("review") or {}).get("note")}, actor, prov)

    def submit(self, text: str, flow_id: str = "autonomous-coding", encounter_id: str | None = None,
               actor: str | None = None, payer: str | None = None, date_of_service: str | None = None,
               charge: float | None = None, intake_hold: str | None = None) -> dict:
        """`intake_hold`: why this note must wait for a coder whatever the coding says (a received document this system
        does not code on its own); it goes to the documents queue with that reason."""
        eid = encounter_id or f"enc-{uuid.uuid4().hex[:10]}"
        g = self.graph(flow_id)
        created = time.time()
        from .edits import PAYERS
        if payer and payer not in PAYERS:
            raise ValueError(f"Unknown payer '{payer}'; use one of {sorted(PAYERS)}")
        if charge is not None:
            if isinstance(charge, bool) or not isinstance(charge, (int, float)) or not math.isfinite(float(charge)) \
                    or charge < 0:
                raise ValueError("charge must be a finite non-negative number")
            charge = float(charge)
        dos = date_of_service or time.strftime("%Y-%m-%d")
        # The customer configuration in force on the date of service is fixed here, so the whole run, and any later
        # replay, uses the same record versions.
        from . import customer_config
        config = customer_config.snapshot(self.root, dos)
        self._event(eid, "EncounterReceived", {"flow_id": flow_id, "chars": len(text), "payer": payer or "none",
                                               "date_of_service": dos, "charge": charge,
                                               "customer_config": config,
                                               **({"intake_hold": intake_hold} if intake_hold else {})}, actor)
        started = time.perf_counter()
        with logsafe.protect(text):
            g.invoke({"encounter_id": eid, "flow_id": flow_id, "text": text, "payer": payer or "none",
                      "date_of_service": dos, "charge": charge, "trace": [], "ports": {}, "outputs": {},
                      "customer_config": config or {}, **({"intake_hold": intake_hold} if intake_hold else {})},
                     self._cfg(eid))
            out = self._index(eid, flow_id, created)
            logger.info("encounter %s processed flow=%s chars=%d status=%s latency_ms=%.1f",
                        eid, flow_id, len(text), out["status"], (time.perf_counter() - started) * 1000)
        self._log_outcome(eid, out, actor)
        return out

    def review(self, eid: str, *args, **kwargs) -> dict:
        """Resume a paused encounter with a coder's decision. Two coders acting on the same encounter are
        handled one after the other, so the second one is told it is no longer waiting for review."""
        with self._review_locks[hash(eid) % len(self._review_locks)]:
            return self._review(eid, *args, **kwargs)

    def _review(self, eid: str, action: str, codes: list[str] | None = None, em: str | None = UNSET,
                note: str | None = None, reason: str | None = None, reviewer: str | None = None,
                to_queue: str | None = None, may=None) -> dict:
        """`may(waiting) -> reason or None`: the caller's question whether this person may act on the case as it
        waits now (its queue, level and trail). Asked here, under the lock, so that it is about this moment."""
        fid = self._flow_of(eid)
        if fid is None:
            raise KeyError(eid)
        view = self.view(eid)
        if view["status"] != "pending_review":
            raise ValueError(f"{eid} is not waiting for review (status: {view['status']})")
        refused = may(view.get("pending") or {}) if may is not None else None
        if refused:
            raise ladder.Refused(refused)
        if action not in _REVIEW_ACTIONS:
            raise ValueError(f"Unknown review action: {action}")
        if codes is not None:
            if not isinstance(codes, list) or len(codes) > 40:
                raise ValueError("codes must be a list of at most 40 ICD-10-CM codes")
            bad = [c for c in codes if not isinstance(c, str) or not _ICD_FORMAT.match(c)]
            if bad:
                raise ValueError(f"Not valid ICD-10-CM code format: {bad}")
            if len(set(codes)) != len(codes):
                raise ValueError("codes must not contain duplicates")
        if em is not UNSET and em is not None and em not in EM_LEVELS:
            raise ValueError(f"Unknown E/M level: {em}")
        if note is not None and (not isinstance(note, str) or len(note) > 2000):
            raise ValueError("note must be at most 2000 characters")
        from .flow import REVIEW_REASONS
        if reason is not None and reason not in REVIEW_REASONS:
            raise ValueError(f"Unknown reason '{reason}'; use one of {sorted(REVIEW_REASONS)}")
        if to_queue is not None and (not isinstance(to_queue, str) or not _QUEUE_FORMAT.match(to_queue)):
            raise ValueError("to_queue must be a short lower-case queue name (letters, digits, '-' or '_')")
        if action == "edit":
            if not codes:
                raise ValueError("An edit needs at least one ICD-10-CM code")
            if not reason:
                raise ValueError("A correction needs a reason (it decides whether the edit may train the model)")
        else:
            if codes is not None or em is not UNSET:
                raise ValueError("codes and em can only be sent with action=edit")
        if action != "escalate" and to_queue is not None:
            raise ValueError("to_queue only applies to escalation")
        if action == "reject" and not (note or "").strip():
            raise ValueError("Rejecting sends a provider query: add a note saying what needs clarifying")
        payload: dict[str, Any] = {"action": action, "note": note, "reason": reason, "reviewer": reviewer}
        if action == "edit":
            payload["codes"] = codes
            if em is not UNSET:  # omitted E/M keeps the proposed level; explicit null clears it
                payload["em"] = em
        waiting = view.get("pending") or {}
        here = waiting.get("queue")
        if action in ladder.MOVE:
            # Up one level, back down one, or sideways to another team's queue (ladder.py). The case stays paused.
            to = ladder.destination(here, waiting.get("home_queue"), action, to_queue)
            must = ladder.needs_note(here, action, to)
            if must and len((note or "").strip()) < ladder.NOTE_MIN:
                raise ValueError(f"Add a note: {must}")
            payload.update(to_queue=to, at=time.time())
        before = (view.get("result") or {})
        proposed_em = (before.get("em") or {}).get("code")
        final_em = payload.get("em", proposed_em) if action == "edit" else None
        self.graph(fid).invoke(Command(resume=payload), self._cfg(eid))
        created = self.conn.execute("SELECT created FROM encounters WHERE id=? AND tenant_id=?",
                                    (eid, self.tenant)).fetchone()[0]
        out = self._index(eid, fid, created)
        kind = {"escalate": "HumanReviewEscalated", "return": "HumanReviewReturned"}.get(action, "HumanReviewCompleted")
        moved = {"from_queue": here, "from_level": ladder.level_of_queue(here),
                 "to_level": ladder.level_of_queue(payload["to_queue"])} if action in ladder.MOVE else {}
        self._event(eid, kind,
                    {"action": action, "reason": reason, "note": note, "to_queue": payload.get("to_queue"), **moved,
                     "proposed_codes": [c["code"] for c in before.get("codes", [])],
                     "final_codes": codes if action == "edit" else None,
                     "proposed_em": proposed_em, "final_em": final_em},
                    reviewer, before.get("provenance"))
        if action not in ladder.MOVE:
            self._log_outcome(eid, out, reviewer)
        return out

    def encounters(self, status: str | None = None, queue: str | None = None, limit: int = 200) -> list[dict]:
        q, args = "SELECT * FROM encounters WHERE tenant_id=?", [self.tenant]
        if status:
            q += " AND status=?"
            args.append(status)
        if queue:
            q += " AND queue=?"
            args.append(queue)
        q += " ORDER BY created DESC LIMIT ?"
        args.append(limit)
        keys = ["encounter_id", "created", "flow_id", "specialty", "status", "decision", "router_score",
                "n_codes", "queue", "preview"]
        return [dict(zip(keys, r)) for r in self.conn.execute(q, args).fetchall()]

    def replay_edits(self, eid: str, payer: str | None = None, date_of_service: str | None = None) -> dict:
        """Re-run today's edit packs on a past claim (or proposal) and compare with what was recorded."""
        from .edits import evaluate
        fid = self._flow_of(eid)
        if fid is None:
            raise KeyError(eid)
        v = self.graph(fid).get_state(self._cfg(eid)).values
        claim, result = v.get("claim") or {}, v.get("result") or {}
        if claim:
            codes, em = [c["code"] for c in claim.get("icd10") or []], (claim.get("em") or {}).get("code")
        else:
            codes, em = (v.get("rules") or {}).get("codes") or [], v.get("em")
        then = claim.get("edits") or result.get("edits")
        now = evaluate(codes, em, v.get("text") or "", payer or (then or {}).get("payer") or v.get("payer"),
                       date_of_service or (then or {}).get("date_of_service") or v.get("date_of_service"))
        key = lambda r: {(f["edit"], f["message"]) for f in (r or {}).get("findings", [])}
        return {"encounter_id": eid, "codes": codes, "em": em, "recorded": then, "replayed": now,
                "same_packs": then is not None and then.get("packs") == now["packs"],
                "added": sorted(m for _, m in key(now) - key(then)),
                "removed": sorted(m for _, m in key(then) - key(now))}

    def stats(self) -> dict:
        rows = self.conn.execute("SELECT status, COUNT(*) FROM encounters WHERE tenant_id=? GROUP BY status",
                                 (self.tenant,)).fetchall()
        return {k: int(v) for k, v in rows}


__all__ = ["Workspace", "FlowError"]
