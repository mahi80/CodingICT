"""Weekly QA sample: a blind re-code of a share of finished claims, scored for agreement.

Draw: a random share (default 5%) of auto-coded and of coder-finished encounters, at least `minimum` of each when that
many exist. Audit: the auditor enters the codes they would bill without seeing the system's codes; only then is the
comparison shown. Every audit is also written to qa_audits.jsonl in the format the router calibration reads
(`train.py --qa-audits`), so QA results tune auto-coding thresholds per code family.
"""
from __future__ import annotations

import datetime as dt
import json
import random
import threading
import time
from pathlib import Path

from .db import DB, tenant_of

COLUMNS = ("encounter_id", "week", "lane", "drawn", "status", "auditor", "audited", "body")


def _wilson_lower(k: int, n: int, z: float = 1.645) -> float | None:
    if not n:
        return None
    p = k / n
    return round((p + z * z / (2 * n) - z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5) / (1 + z * z / n), 4)


def family(code: str) -> str:
    return code.replace(".", "")[:3].upper()


class QA:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.lock = threading.Lock()
        # PostgreSQL when DATABASE_URL is set (the workspace's old qa.sqlite is carried over once), else the file.
        self.db = DB(self.root / "qa.sqlite", tenant=tenant_of(self.root))
        self.db.store_table("qa_items", "encounter_id TEXT, week TEXT, lane TEXT, drawn REAL, status TEXT, auditor TEXT, "
                                        "audited REAL, body TEXT", key="encounter_id, week")
        self.db.adopt_sqlite(self.root / "qa.sqlite", "qa", {"qa_items": ("qa_items", COLUMNS)})

    def now(self) -> float:
        return time.time()

    def week(self) -> str:
        y, w, _ = dt.date.fromtimestamp(self.now()).isocalendar()
        return f"{y}-W{w:02d}"

    def draw(self, ws, pct: float = 5.0, minimum: int = 3, seed: int | None = None) -> dict:
        week = self.week()
        done = {r[0] for r in self.db.execute("SELECT encounter_id FROM qa_items").fetchall()}
        rows = [r for r in ws.encounters("finalized", None, 5000) if r["encounter_id"] not in done]
        lanes = {"auto": [r for r in rows if r.get("decision") == "auto"], "coder": [r for r in rows if r.get("decision") != "auto"]}
        rng = random.Random(seed)
        picked = []
        for lane, pool in lanes.items():
            k = min(len(pool), max(minimum, round(len(pool) * pct / 100)))
            picked += [(lane, r) for r in rng.sample(pool, k)]
        with self.db.transaction() as tx:
            for lane, r in picked:
                tx.execute(f"INSERT INTO qa_items ({', '.join(COLUMNS)}) VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                           (r["encounter_id"], week, lane, self.now(), "open", None, None, json.dumps({})))
        return {"week": week, "drawn": len(picked), "auto": sum(1 for l, _ in picked if l == "auto"),
                "coder": sum(1 for l, _ in picked if l == "coder"), "pool": {k: len(v) for k, v in lanes.items()}}

    def items(self, week: str | None = None) -> list[dict]:
        q = "SELECT encounter_id, week, lane, drawn, status, auditor, audited, body FROM qa_items"
        rows = self.db.execute(q + (" WHERE week=?" if week else "") + " ORDER BY drawn", (week,) if week else ()).fetchall()
        out = []
        for e, w, lane, drawn, status, auditor, audited, body in rows:
            b = json.loads(body)
            out.append({"encounter_id": e, "week": w, "lane": lane, "status": status, "auditor": auditor, "audited": audited,
                        **({"result": b} if status == "audited" else {})})
        return out

    def note_for_audit(self, ws, eid: str) -> dict:
        """What the auditor sees before auditing: the note only, never the system's codes."""
        v = ws.view(eid) or {}
        return {"encounter_id": eid, "text": v.get("text") or (v.get("input") or {}).get("text") or "",
                "specialty": v.get("specialty")}

    def audit(self, ws, eid: str, auditor: str, codes: list[str], note: str = "") -> dict:
        r = self.db.execute("SELECT lane, status, week FROM qa_items WHERE encounter_id=? ORDER BY drawn DESC", (eid,)).fetchone()
        if not r:
            raise LookupError(f"{eid} is not in the QA sample")
        if r[1] == "audited":
            raise ValueError("this encounter has already been audited")
        claim = (ws.view(eid) or {}).get("claim") or {}
        coder = claim.get("reviewer") or claim.get("by")
        if coder and coder.lower() == auditor.lower():
            raise ValueError("the coder who finished this claim cannot audit it")
        proposed = sorted({c["code"].upper() for c in claim.get("icd10") or []})
        final = sorted({c.strip().upper() for c in codes if c.strip()})
        if not final:
            raise ValueError("enter the codes you would bill")
        fams = sorted({family(c) for c in proposed} | {family(c) for c in final})
        fam_ok = {f: {c for c in proposed if family(c) == f} == {c for c in final if family(c) == f} for f in fams}
        result = {"proposed_codes": proposed, "final_codes": final, "agreed": proposed == final,
                  "missed": [c for c in final if c not in proposed], "extra": [c for c in proposed if c not in final],
                  "family_results": fam_ok, "router_score": claim.get("router_score"), "lane": r[0], "note": note}
        with self.lock:
            # Only an open item can be audited: two auditors submitting at once cannot both record a result.
            done = self.db.execute("UPDATE qa_items SET status='audited', auditor=?, audited=?, body=? "
                                   "WHERE encounter_id=? AND week=? AND status='open'",
                                   (auditor, self.now(), json.dumps(result), eid, r[2])).rowcount
            if done != 1:
                raise ValueError("this encounter has already been audited")
            with open(self.root / "qa_audits.jsonl", "a") as f:
                f.write(json.dumps({"encounter_id": eid, "auditor": auditor, "at": self.now(), "score": result["router_score"],
                                    **{k: result[k] for k in ("proposed_codes", "final_codes", "agreed", "family_results")}}) + "\n")
        return {"encounter_id": eid, **result}

    def report(self, week: str | None = None) -> dict:
        done = [i for i in self.items(week) if i["status"] == "audited"]
        out = {"week": week or "all", "audited": len(done), "open": sum(1 for i in self.items(week) if i["status"] == "open"), "lanes": {}}
        for lane in ("auto", "coder"):
            xs = [i for i in done if i["lane"] == lane]
            k = sum(1 for i in xs if i["result"]["agreed"])
            out["lanes"][lane] = {"audited": len(xs), "agreed": k, "agreement_pct": round(100 * k / len(xs), 1) if xs else None,
                                  "lower_bound_pct": round(100 * _wilson_lower(k, len(xs)), 1) if xs else None}
        fam: dict[str, list[bool]] = {}
        for i in done:
            for f, ok in i["result"]["family_results"].items():
                fam.setdefault(f, []).append(ok)
        out["families"] = sorted(({"family": f, "audited": len(v), "agreement_pct": round(100 * sum(v) / len(v), 1)}
                                  for f, v in fam.items()), key=lambda x: (x["agreement_pct"], -x["audited"]))[:20]
        out["note"] = ("Agreement between the claim as finished and a blind re-code. The lower bound is a 95% one-sided "
                       "Wilson bound; small samples give wide bounds.")
        return out
