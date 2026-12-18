"""Governed model releases (Milestone 9): shadow comparison, approved promotion, a release ledger and rollback.

- **Ledger.** Every change of the live model (``champion.json``) is appended to ``releases.jsonl`` with who asked, who
  approved, why, the evidence, and the model's fingerprint: the SHA-256 of its signed artifact manifest, which itself
  holds the SHA-256 of every model file. A release is reproducible because the exact bytes are named.
- **Shadow.** A candidate and the live model both code the same coder-verified encounters (approved or corrected in
  review) recorded *after* the candidate was trained, so nothing it learned from is used to judge it. Neither result
  reaches a claim. The report says where each was right and the other wrong.
- **Promotion.** With ``CODINGICT_PROMOTION=approval`` (the default) a candidate goes live only when a person
  approves it, that person is not the one who nominated it, its shadow report has enough cases, and it is not worse
  than the live model on them. ``auto`` keeps the older behaviour: a run that passes the offline gate goes live, and
  the ledger still records it.
- **Rollback.** One step back to the previous release, or to a named earlier one, after checking that its files still
  match the fingerprint recorded when it was released.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

LEDGER = "releases.jsonl"


class ReleaseError(ValueError):
    pass


def mode() -> str:
    return "auto" if os.environ.get("CODINGICT_PROMOTION", "approval").lower() == "auto" else "approval"


def min_shadow() -> int:
    return max(1, int(os.environ.get("CODINGICT_SHADOW_MIN", "20")))


def fingerprint(model_dir: Path) -> str | None:
    """SHA-256 of the signed manifest (artifact.json), which lists the SHA-256 of every model file."""
    m = model_dir / "model" / "artifact.json"
    return hashlib.sha256(m.read_bytes()).hexdigest() if m.exists() else None


def _ledger(root: Path) -> Path:
    return root / LEDGER


def history(root: Path) -> list[dict]:
    p = _ledger(root)
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def _append(root: Path, entry: dict) -> dict:
    entry = {"seq": len(history(root)) + 1, "at": time.time(), **entry}
    with _ledger(root).open("a") as f:
        f.write(json.dumps(entry, sort_keys=True) + "\n")
    return entry


def set_champion(champion_path: Path, model_dir: Path, *, action: str, by: str, reason: str,
                 approved_by: str | None = None, evidence: dict | None = None, live: str | None = None) -> dict:
    """Make model_dir the live model and record it. The only place champion.json is written.
    live: the model serving now, for when no champion.json exists yet (the workspace default is live)."""
    root = champion_path.parent
    prev = (json.loads(champion_path.read_text()).get("model") if champion_path.exists() else None) or live
    fp = fingerprint(model_dir)
    champion_path.write_text(json.dumps({"model": model_dir.name, "previous": prev, "promoted_at": time.time(),
                                         "reason": reason, "approved_by": approved_by, "fingerprint": fp}))
    return _append(root, {"action": action, "model": model_dir.name, "previous": prev, "by": by,
                          "approved_by": approved_by, "reason": reason, "fingerprint": fp, "evidence": evidence or {}})


def gate_passed(champion_path: Path, model_dir: Path, by: str, reason: str, evidence: dict | None = None,
                base: str | None = None) -> str:
    """Called by a training run whose candidate passed the offline gate. In approval mode it is only nominated."""
    if mode() == "auto":
        set_champion(champion_path, model_dir, action="auto_promoted", by=by, reason=reason, evidence=evidence,
                     live=base)
        return f"champion -> {model_dir.name}"
    nominate_dir(champion_path.parent, model_dir, by, reason, evidence)
    return f"{model_dir.name} nominated; it goes live when a person approves it after a shadow comparison"


# ------------------------------------------------------------------ shadow comparison
def _verified(feedback_path: Path, after: float) -> list[dict]:
    if not feedback_path.exists():
        return []
    out = []
    for line in feedback_path.read_text().splitlines():
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("action") in ("approve", "edit") and r.get("text") and float(r.get("ts") or 0) > after:
            out.append(r)
    return out


def _claim(result: dict) -> tuple[frozenset, str | None]:
    codes = frozenset(c["code"] if isinstance(c, dict) else c for c in result.get("codes") or [])
    em = result.get("em")
    return codes, (em.get("code") if isinstance(em, dict) else em)


def shadow(ws, candidate: str, limit: int = 200) -> dict:
    """Code coder-verified encounters with both models. Stored as shadow.json in the candidate's directory."""
    live = ws.champion()
    if candidate == live:
        raise ReleaseError(f"{candidate} is already the live model")
    cdir = ws.model_dir(candidate)
    trained = (cdir / "model" / "pipeline.json").stat().st_mtime
    recs = _verified(ws.feedback_path, trained)[-max(1, min(limit, 1000)):]
    a, b = ws.pipeline(live), ws.pipeline(candidate)
    rows = []
    for r in recs:
        gold = (frozenset(r.get("final_codes") or []), r.get("final_em"))
        pa, pb = _claim(a.code(r["text"])), _claim(b.code(r["text"]))
        rows.append({"encounter_id": r.get("encounter_id"), "live_ok": pa == gold, "candidate_ok": pb == gold,
                     "agree": pa == pb, "gold": sorted(gold[0]), "live": sorted(pa[0]), "candidate": sorted(pb[0])})
    n = len(rows)
    live_ok = sum(x["live_ok"] for x in rows)
    cand_ok = sum(x["candidate_ok"] for x in rows)
    rep = {"candidate": candidate, "live": live, "candidate_fingerprint": fingerprint(cdir),
           "live_fingerprint": fingerprint(ws.model_dir(live)), "cases": n, "after": trained,
           "live_correct": live_ok, "candidate_correct": cand_ok,
           "candidate_only_correct": sum(x["candidate_ok"] and not x["live_ok"] for x in rows),
           "live_only_correct": sum(x["live_ok"] and not x["candidate_ok"] for x in rows),
           "agreement": (sum(x["agree"] for x in rows) / n) if n else None,
           "disagreements": [x for x in rows if not x["agree"]][:20], "at": time.time(),
           "basis": "coder-approved or corrected encounters recorded after the candidate was trained"}
    rep["verdict"] = _verdict(rep)
    (cdir / "shadow.json").write_text(json.dumps(rep, indent=2))
    return rep


def _verdict(rep: dict) -> str:
    if rep["cases"] < min_shadow():
        return f"not enough cases: {rep['cases']} of {min_shadow()} needed"
    if rep["candidate_only_correct"] < rep["live_only_correct"]:
        return (f"worse than the live model: right where it was wrong on {rep['candidate_only_correct']}, "
                f"wrong where it was right on {rep['live_only_correct']}")
    return "eligible"


# ------------------------------------------------------------------ nominate, approve, roll back
def _pending(root: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for e in history(root):
        if e["action"] == "nominated":
            out[e["model"]] = e
        elif e["action"] in ("promoted", "rejected", "auto_promoted") and e["model"] in out:
            out.pop(e["model"])
    return out


def nominate_dir(root: Path, model_dir: Path, by: str, reason: str, evidence: dict | None = None) -> dict:
    if model_dir.name in _pending(root):
        raise ReleaseError(f"{model_dir.name} is already waiting for approval")
    return _append(root, {"action": "nominated", "model": model_dir.name, "by": by, "reason": reason,
                          "fingerprint": fingerprint(model_dir), "evidence": evidence or {}})


def nominate(ws, candidate: str, by: str, reason: str) -> dict:
    cdir = ws.model_dir(candidate)
    if candidate == ws.champion():
        raise ReleaseError(f"{candidate} is already the live model")
    return nominate_dir(ws.root, cdir, by, reason)


def approve(ws, candidate: str, approver: str, note: str) -> dict:
    nom = _pending(ws.root).get(candidate)
    if not nom:
        raise ReleaseError(f"{candidate} has not been nominated for release")
    if approver.lower() == str(nom["by"]).lower():
        raise ReleaseError("the person who nominated a model cannot approve it")
    cdir = ws.model_dir(candidate)
    if fingerprint(cdir) != nom["fingerprint"]:
        raise ReleaseError("the model's files changed after it was nominated; nominate it again")
    sp = cdir / "shadow.json"
    if not sp.exists():
        raise ReleaseError("run the shadow comparison first")
    rep = json.loads(sp.read_text())
    if rep["live"] != ws.champion() or rep["candidate_fingerprint"] != nom["fingerprint"]:
        raise ReleaseError("the shadow report was made against a different live model or files; run it again")
    if _verdict(rep) != "eligible":
        raise ReleaseError(f"shadow comparison: {_verdict(rep)}")
    entry = set_champion(ws.champion_path, cdir, action="promoted", by=nom["by"], approved_by=approver,
                         reason=note or nom["reason"], live=ws.champion(),
                         evidence={k: rep[k] for k in ("cases", "live_correct", "candidate_correct",
                                                       "candidate_only_correct", "live_only_correct", "agreement")})
    ws.forget_model(candidate)
    return entry


def reject(ws, candidate: str, by: str, note: str) -> dict:
    if candidate not in _pending(ws.root):
        raise ReleaseError(f"{candidate} is not waiting for approval")
    return _append(ws.root, {"action": "rejected", "model": candidate, "by": by, "reason": note})


def rollback(ws, by: str, reason: str, to: str | None = None) -> dict:
    """Back to the previous live model (or a named earlier release), if its files still match what was released."""
    if not reason.strip():
        raise ReleaseError("a rollback needs a reason")
    live = ws.champion()
    released = [e for e in history(ws.root) if e["action"] in ("promoted", "auto_promoted", "rolled_back", "baseline")]
    if to is None:
        cur = json.loads(ws.champion_path.read_text()) if ws.champion_path.exists() else {}
        to = cur.get("previous")
        if not to:
            raise ReleaseError("there is no earlier release to go back to")
    if to == live:
        raise ReleaseError(f"{to} is already the live model")
    tdir = ws.model_dir(to)
    want = next((e["fingerprint"] for e in reversed(released) if e["model"] == to and e.get("fingerprint")), None)
    if want and fingerprint(tdir) != want:
        raise ReleaseError(f"{to}'s files no longer match the release fingerprint; it cannot be restored as released")
    from .models.artifacts import verify_model
    verify_model(tdir / "model")
    return set_champion(ws.champion_path, tdir, action="rolled_back", by=by, reason=reason, live=live,
                        evidence={"from": live, "fingerprint_checked": bool(want)})


def status(ws) -> dict:
    live = ws.champion()
    return {"mode": mode(), "min_shadow_cases": min_shadow(), "live": live,
            "live_fingerprint": fingerprint(ws.model_dir(live)),
            "pending": list(_pending(ws.root).values()), "history": history(ws.root)[-50:]}
