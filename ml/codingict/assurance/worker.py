"""The assurance run: find auto-coded encounters not yet checked, re-verify them, record the result, demote what
fails. Reads the workspace only through ReadOnlyWorkspace."""
from __future__ import annotations

import os
import time
from collections import Counter

from .checks import reverify
from .controls import Controls
from .store import AssuranceStore

READS = ("view", "encounters", "audit", "root", "tenant")


class ReadOnlyWorkspace:
    """Only the reads assurance needs. Anything else (submit, review, save_flow...) is not reachable from here."""

    def __init__(self, ws):
        object.__setattr__(self, "_ws", ws)

    def __getattr__(self, name):
        if name not in READS:
            raise AttributeError(f"assurance has read-only access to the workspace; '{name}' is not available")
        return getattr(object.__getattribute__(self, "_ws"), name)

    def __setattr__(self, name, value):
        raise AttributeError("assurance cannot change the workspace")


def demote_at() -> int:
    return max(1, int(os.environ.get("CODINGICT_ASSURANCE_DEMOTE_AT", "1")))


def window_days() -> float:
    return float(os.environ.get("CODINGICT_ASSURANCE_WINDOW_DAYS", "7"))


def _dos(ws: ReadOnlyWorkspace, eid: str) -> str | None:
    for e in ws.audit(eid):
        if e["event_type"] == "EncounterReceived":
            return (e.get("payload") or {}).get("date_of_service")
    return None


def run_once(ws, market: str, limit: int = 200) -> dict:
    ro = ws if isinstance(ws, ReadOnlyWorkspace) else ReadOnlyWorkspace(ws)
    store, controls = AssuranceStore(ro.root), Controls(ro.root)
    store.adopt()       # PostgreSQL mode only: bring the file log across before anything is added to it
    seen = store.checked()
    done, failed = 0, 0
    for row in ro.encounters(status="finalized", limit=limit):
        eid = row["encounter_id"]
        if row.get("decision") != "auto" or eid in seen:
            continue
        view = ro.view(eid)
        if not view or (view.get("claim") or {}).get("source") != "autonomous":
            continue
        dos = _dos(ro, eid)
        findings = reverify(view, dos, market, ro.root)
        llm = (view.get("result") or {}).get("llm") or {}
        store.append("reverified", {"encounter_id": eid, "date_of_service": dos, "market": market,
                                    "codes": [d["code"] for d in (view.get("claim") or {}).get("icd10") or []],
                                    "findings": findings, "hard": sum(f["severity"] == "hard" for f in findings),
                                    "llm_disagreed": bool(llm) and not llm.get("agree", True)})
        done += 1
        failed += any(f["severity"] == "hard" for f in findings)
    demoted = _apply_authority(store, controls)
    return {"reverified": done, "with_hard_findings": failed, "demoted": demoted,
            "chain": store.verify()["entries"]}


def _apply_authority(store: AssuranceStore, controls: Controls) -> list[str]:
    since = time.time() - window_days() * 86400
    hard = Counter()
    examples: dict[str, list] = {}
    for e in store.entries("reverified"):
        if e["at"] < since:
            continue
        for f in e["findings"]:
            if f["severity"] != "hard":
                continue
            fams = [f["family"]] if f["family"] else sorted({c.split(".")[0][:3] for c in e["codes"]})
            for fam in fams:
                hard[fam] += 1
                examples.setdefault(fam, []).append({"encounter_id": e["encounter_id"], "rule": f["rule"]})
    current = controls.load().get("families") or {}
    newly = []
    for fam, n in sorted(hard.items()):
        if n >= demote_at() and fam not in current:
            reason = f"{n} hard finding(s) on auto-coded claims in {window_days():g} days"
            controls.demote(fam, reason, {"examples": examples[fam][:5]})
            store.append("demoted", {"family": fam, "reason": reason, "examples": examples[fam][:5]})
            from ..ops_alerts import raise_alert
            raise_alert(store.dir.parent, f"assurance.demoted.{fam}", "critical",
                        f"Auto-coding paused for {fam}", f"{reason}; claims in {fam} now go to a coder until an admin "
                        "restores it with a reason (QA audit page)", "assurance")
            newly.append(fam)
    return newly
