"""The review ladder's automatic parts (the rules of the ladder itself are in ladder.py):

1. Rules that start a case with a team lead instead of a coder (CODINGICT_LADDER_TEAM_LEAD_WHEN, comma separated):
       unsettled_ai_objection   the AI second opinion objected and no rule settled the objection
       hard_finding             a hard validation finding (a guideline conflict, an invalid code, an unusual note)
       charge_over:<amount>     the claim's charge is above the amount
       em:<code>|<code>         the E/M level is one of these (for example em:99215|99205)
   Empty (the default): every case starts with a coder, as before. Each rule that applies is named in the case's
   reasons, so the team lead sees why it came to them.

2. A time limit (CODINGICT_LADDER_HOURS, default 0 = off; 0.5 is half an hour): a case that has waited longer than this at the coder level
   is passed up to a team lead by the system, with a note saying so. A case waiting longer than this with a team lead
   or a physician is not moved (a physician is asked clinical questions, not given overflow); an alert reminds
   whoever watches the alerts instead. Cases that arrived before CODINGICT_LADDER_FROM, and the Showcase's own cases
   (which wait on purpose), are left alone.

3. Notices: when a case reaches a team lead or a physician, a notice goes to the alert channel when one is set
   (ALERT_WEBHOOK_URL or the alert mail settings, ops_alerts.deliver). Nothing is stored for it, so it never piles up
   on the alerts page. Every page also shows how many cases wait at the caller's levels (GET /review-ladder).
"""
from __future__ import annotations

import os
import time

from . import ladder

SYSTEM = "system:ladder-timer"


def _rules() -> list[str]:
    return [r.strip().lower() for r in os.environ.get("CODINGICT_LADDER_TEAM_LEAD_WHEN", "").split(",") if r.strip()]


def start_reasons(s: dict, result: dict) -> list[str]:
    """Which of the configured rules put this case with a team lead from the start, as sentences. Worked out from the
    encounter's own state, so it is the same every time the review step runs again."""
    out = []
    for rule in _rules():
        if rule == "unsettled_ai_objection":
            v = s.get("llm") or result.get("llm") or {}
            objections = (v.get("verification") or {}).get("objections") or []
            disagreed = v.get("agree") is False and not v.get("agree_after_verification")
            if disagreed and (not objections or any(o.get("outcome") == "unresolved" for o in objections)):
                out.append("Started with a team lead: the AI second opinion objected and no rule settled it")
        elif rule == "hard_finding":
            if any(f.get("severity") == "hard" for f in result.get("validation") or []):
                out.append("Started with a team lead: a hard validation finding")
        elif rule.startswith("charge_over:"):
            try:
                limit = float(rule.split(":", 1)[1])
            except ValueError:
                continue
            if s.get("charge") is not None and float(s["charge"]) > limit:
                out.append(f"Started with a team lead: the charge {float(s['charge']):,.2f} is above {limit:,.2f}")
        elif rule.startswith("em:"):
            levels = {x.strip() for x in rule.split(":", 1)[1].split("|") if x.strip()}
            em = (result.get("em") or {}).get("code") if isinstance(result.get("em"), dict) else result.get("em")
            if em and em in levels:
                out.append(f"Started with a team lead: E/M level {em}")
    return out


def hours() -> float:
    try:
        return max(0.0, float(os.environ.get("CODINGICT_LADDER_HOURS", "0") or 0))
    except ValueError:
        return 0.0


def since() -> float:
    """CODINGICT_LADDER_FROM (an ISO date and time, UTC unless it says otherwise): only cases that arrived after it are
    moved by the time limit, so turning the limit on does not move everything already waiting at once."""
    import datetime as dt
    raw = os.environ.get("CODINGICT_LADDER_FROM", "").strip()
    if not raw:
        return 0.0
    try:
        t = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return 0.0
    return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).timestamp()


def _waiting_since(view: dict, created: float) -> float:
    passed = (view.get("pending") or {}).get("passed") or []
    return float(passed[-1].get("at") or created) if passed else created


def notify(root, eid: str, level: int, note: str | None, by: str | None) -> None:
    """Tell the alert channel that a case now waits at a higher level. Never raises; stores nothing."""
    if level < 2:
        return
    send(f"ladder.{eid}", f"Waiting for a {ladder.NAMES[level]}: {eid}",
         f"Passed up by {by or 'someone'}: {(note or '').strip()[:300]}")


def send(key: str, title: str, detail: str) -> None:
    """Deliver a notice in the background, so a slow channel never holds up the person who moved the case."""
    import threading

    def go():
        try:
            from . import ops_alerts
            ops_alerts.deliver({"key": key, "severity": "info", "title": title, "detail": detail, "source": "ladder"})
        except Exception:  # noqa: BLE001 - a notice must never stop the case moving
            pass
    threading.Thread(target=go, name="ladder-notice", daemon=True).start()


def timer(ws, now: float | None = None, limit: int = 5000) -> dict:
    """Move up what has waited too long at the coder level; remind about what waits too long above it."""
    h = hours()
    if h <= 0:
        return {"enabled": False}
    now = time.time() if now is None else now
    moved, reminded = [], []
    from .demo import SHOWCASE_FLOW
    start = since()
    for row in ws.encounters(status="pending_review", limit=limit):
        created = float(row.get("created") or now)
        if now - created < h * 3600:
            continue                                   # cannot have waited long enough at any level
        if created < start or row.get("flow_id") == SHOWCASE_FLOW:
            continue                                   # waiting from before the limit was set, or a Showcase case
        eid = row["encounter_id"]
        view = ws.view(eid)
        waiting = view.get("pending") or {}
        level = ladder.level_of_queue(waiting.get("queue"))
        waited = (now - _waiting_since(view, created)) / 3600
        if waited < h:
            continue
        if level == 1:
            note = f"Waited {waited:.0f} hours with a coder (the limit is {h:g}); passed up by the time limit"
            try:
                ws.review(eid, "escalate", note=note, reviewer=SYSTEM)
                moved.append(eid)
                notify(ws.root, eid, 2, note, SYSTEM)
            except (KeyError, ValueError):
                continue                               # decided or moved meanwhile
        else:
            from . import ops_alerts
            ops_alerts.raise_alert(ws.root, f"ladder.overdue.{eid}", "warning",
                                   f"{eid} has waited {waited:.0f} hours for a {ladder.NAMES[level]}",
                                   f"The time limit is {h:g} hours. Open it in the review queue.", "ladder")
            reminded.append(eid)
    return {"enabled": True, "hours": h, "moved": moved, "reminded": reminded}


def waiting_counts(ws) -> dict[int, int]:
    counts = {n: 0 for n in ladder.NAMES}
    for row in ws.encounters(status="pending_review", limit=5000):
        counts[ladder.level_of_queue(row.get("queue"))] += 1
    return counts
