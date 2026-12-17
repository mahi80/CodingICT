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
            r = e2e.run(ws, case["text"], flow_id, ACTOR, None, dos, bill_text=(ROOT / b["bill_file"]).read_text(),
                        policy_id=b["policy_id"])
            rec.update(encounter_id=r["encounter_id"], got="e2e complete" if r["stage"] == "complete" else "e2e stopped at a coder",
                       ok=r["stage"] == "complete", payable=(r.get("estimate") or {}).get("totals", {}).get("payable"))
        else:
            sub = ws.submit(case["text"], flow_id, None, ACTOR, None, dos)
            eid = sub["encounter_id"]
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
        out.append(rec)
    m = {"created": time.time(), "date_of_service": dos, "synthetic": True, "cases": out,
         "all_as_expected": all(c["ok"] for c in out)}
    _manifest(ws).write_text(json.dumps(m, indent=1))
    return load(ws)
