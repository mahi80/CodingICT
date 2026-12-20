"""Confidence sets by split conformal prediction: which diagnosis codes the model cannot rule out for a note, at a
chosen coverage (default 90%).

How it is calibrated. On notes the model never trained on, each code that is truly on the note gets a score
s = 1 - p(code). The calibration keeps q, the ceil((n+1)(1-alpha))/n quantile of those n scores. For a new note the
set is every code with 1 - p <= q, that is p >= 1 - q. Under exchangeability, a code that is truly on a new note is in
its set with probability at least 1 - alpha (marginal coverage over codes; it is not a promise about any one note).

Where the notes come from (`source`):
  reviews    encounters a coder decided (approved or corrected), with the coder's final codes as the truth: the
             real thing, used once there are at least MIN_REVIEWED decided codes
  synthetic  freshly generated synthetic notes, with a seed the training never used: shows the method works, says
             nothing about real charts, and is labelled so

The set is a reason to look, not a decision: a code in the set that was not proposed may be worth checking; nothing
is added to a claim because of it. Calibrations are kept per model in <workspace>/conformal/<model>.json, outside the
signed model folder.
"""
from __future__ import annotations

import json
import math
import time
from pathlib import Path

ALPHA = 0.10
MIN_REVIEWED = 200
SYNTHETIC_SEED = 20261220


def _path(root: Path, model: str) -> Path:
    return Path(root) / "conformal" / f"{model}.json"


def quantile(scores: list[float], alpha: float) -> float:
    n = len(scores)
    if n == 0:
        raise ValueError("no calibration scores")
    k = min(n, math.ceil((n + 1) * (1 - alpha)))
    return float(sorted(scores)[k - 1])


def scores_for(pipe, texts: list[str], truths: list[list[str]]) -> list[float]:
    labels = list(pipe.labels)
    index = {l: i for i, l in enumerate(labels)}
    pt = pipe.transformer.predict_proba(texts)
    pb = pipe.baseline.predict_proba(texts)
    p = pipe.combine(pt, pb)
    out = []
    for row, truth in zip(p, truths):
        for code in truth:
            if code in index:
                out.append(1.0 - float(row[index[code]]))
    return out


def _reviewed(ws, limit: int = 5000) -> tuple[list[str], list[list[str]]]:
    """Notes a coder decided, and the codes the coder kept: approved as proposed, or corrected."""
    texts, truths = [], []
    rows = ws.conn.execute(
        "SELECT encounter_id, payload FROM events WHERE tenant_id=? AND event_type='HumanReviewCompleted' "
        "ORDER BY occurred_at DESC LIMIT ?", (ws.tenant, limit)).fetchall()
    for eid, payload in rows:
        try:
            p = json.loads(payload) if isinstance(payload, str) else (payload or {})
        except ValueError:
            continue
        if p.get("action") == "approve":
            final = p.get("proposed_codes") or []
        elif p.get("action") == "edit":
            final = p.get("final_codes") or []
        else:
            continue
        view = ws.view(eid) or {}
        text = view.get("text")
        if text and final:
            texts.append(text)
            truths.append(list(final))
    return texts, truths


def calibrate(ws, alpha: float = ALPHA, synthetic_notes: int = 600, model: str | None = None) -> dict:
    pipe = ws.pipeline(model)
    name = ws.resolve(model)
    texts, truths = _reviewed(ws)
    decided = sum(len(t) for t in truths)
    if decided >= MIN_REVIEWED:
        source = "reviews"
    else:
        from .synth import generate
        encs = generate(synthetic_notes, seed=SYNTHETIC_SEED)
        texts, truths, source = [e.text for e in encs], [list(e.codes) for e in encs], "synthetic"
    scores = scores_for(pipe, texts, truths)
    q = quantile(scores, alpha)
    out = {"model": name, "alpha": alpha, "coverage": round(1 - alpha, 3), "qhat": round(q, 6),
           "probability_floor": round(max(0.0, 1 - q), 6), "n_codes": len(scores), "n_notes": len(texts),
           "source": source, "reviewed_codes_available": decided, "at": time.time(),
           "note": ("Calibrated on synthetic notes: the method works; it says nothing about real charts."
                    if source == "synthetic" else "Calibrated on coders' own decisions in this workspace.")}
    f = _path(ws.root, name)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(out, indent=2))
    return out


def load(root: Path, model: str) -> dict | None:
    f = _path(root, model)
    try:
        return json.loads(f.read_text()) if f.is_file() else None
    except (OSError, ValueError):
        return None


def set_for(view: dict, cal: dict) -> dict:
    """The confidence set of an encounter from what its result already holds (the codes the model scored above 0.05)."""
    r = view.get("result") or {}
    floor = float(cal["probability_floor"])
    cands = r.get("candidates") or []
    members = [c for c in cands if float(c.get("confidence") or 0) >= floor]
    proposed = {c.get("code") for c in r.get("codes") or []}
    out = {"coverage": cal["coverage"], "source": cal["source"], "model": cal["model"], "note": cal["note"],
           "codes": [{"code": c["code"], "title": c.get("title"), "confidence": round(float(c["confidence"]), 3),
                      "proposed": c["code"] in proposed} for c in members],
           "not_proposed": [c["code"] for c in members if c["code"] not in proposed]}
    if floor < 0.05:
        out["incomplete"] = ("the calibration reaches below the 0.05 the result keeps, so codes scored lower may also "
                             "belong in the set")
    return out
