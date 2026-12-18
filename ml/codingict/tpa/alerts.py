"""Email alerts for cashless claims: a time limit about to run out or already missed, and document reminders due.

Each alert has a key, and a key is emailed once, so a running worker never repeats itself. Recipients: the person the
claim is assigned to, else the desk list in ALERT_TO. Mail goes through the SMTP server you configure
(SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, ALERT_FROM); without it alerts are listed but not sent.
"""
from __future__ import annotations

import os
import smtplib
import time
from email.message import EmailMessage
from pathlib import Path

from ..db import DB, tenant_of


def smtp_settings() -> dict | None:
    host = os.environ.get("SMTP_HOST")
    sender = os.environ.get("ALERT_FROM")
    if not host or not sender:
        return None
    return {"host": host, "port": int(os.environ.get("SMTP_PORT", "587")), "user": os.environ.get("SMTP_USER"),
            "password": os.environ.get("SMTP_PASSWORD"), "from": sender,
            "desk": [a.strip() for a in os.environ.get("ALERT_TO", "").split(",") if a.strip()]}


def collect(claims) -> list[dict]:
    out = []
    for row in claims.list():
        c = claims.get(row["id"])
        ck = c.get("clock")
        if ck and ck["status"] in ("due_soon", "overdue"):
            late = ck["status"] == "overdue"
            out.append({"key": f"{c['id']}:{ck['clock']}:{int(ck['started'])}:{ck['status']}", "claim": c["id"],
                        "to": c.get("assigned_to"), "urgent": late,
                        "subject": f"{'Missed' if late else 'Due soon'}: {ck['label'].lower()} for {c['patient']} ({c['id']})",
                        "body": (f"{ck['label']} for {c['patient']} at {c['hospital']} "
                                 + (f"is {-ck['minutes_left']:.0f} minutes past the {ck['limit_minutes']}-minute IRDAI limit."
                                    if late else f"has {ck['minutes_left']:.0f} of {ck['limit_minutes']} minutes left."))})
    for r in claims.reminders_due():
        out.append({"key": f"{r['id']}:docs:{r['remind_on']}", "claim": r["id"], "to": claims.get(r["id"]).get("assigned_to"),
                    "urgent": False, "subject": f"Documents still missing: {r['patient']} ({r['id']})",
                    "body": f"Claim {r['id']} at {r['hospital']} is waiting for: {', '.join(r['missing'])}. "
                            "Send the reminder to the hospital or patient."})
    return out


class Sent:
    """Which alerts have gone out, so none is sent twice. PostgreSQL when DATABASE_URL is set (the workspace's old
    alerts.sqlite is carried over once), else the file."""

    def __init__(self, path: Path):
        self.db = DB(Path(path), tenant=tenant_of(Path(path).parent))
        self.t = "tpa_alerts_sent" if self.db.kind == "postgres" else "sent"
        self.db.store_table(self.t, "key TEXT NOT NULL, at REAL, recipients TEXT", key="key")
        self.db.adopt_sqlite(Path(path), "tpa_alerts", {self.t: ("sent", ("key", "at", "recipients"))})

    def has(self, key: str) -> bool:
        return self.db.execute(f"SELECT 1 FROM {self.t} WHERE key=?", (key,)).fetchone() is not None

    def mark(self, key: str, recipients: list[str]) -> None:
        self.db.execute(f"INSERT INTO {self.t} (key, at, recipients) VALUES (?,?,?) ON CONFLICT DO NOTHING",
                        (key, time.time(), ",".join(recipients)))


def run(claims, sent: Sent, mailer=None, settings: dict | None = None) -> dict:
    """Send every new alert once. `mailer(msg, settings)` is injectable for tests; the default uses SMTP."""
    cfg = settings if settings is not None else smtp_settings()
    alerts = collect(claims)
    fresh = [a for a in alerts if not sent.has(a["key"])]
    if cfg is None:
        return {"configured": False, "alerts": alerts, "new": len(fresh), "sent": 0,
                "note": "Email is not configured: set SMTP_HOST, ALERT_FROM and ALERT_TO (and SMTP_USER/SMTP_PASSWORD)."}
    send = mailer or _smtp_send
    done, failed = 0, []
    for a in fresh:
        to = [a["to"]] if a.get("to") else cfg["desk"]
        if not to:
            failed.append({"key": a["key"], "why": "no assignee and ALERT_TO is empty"})
            continue
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = cfg["from"], ", ".join(to), a["subject"]
        if a["urgent"]:
            msg["X-Priority"] = "1"
        msg.set_content(a["body"] + "\n\nThis alert is sent once. Open the Cashless claims screen to act.")
        try:
            send(msg, cfg)
        except Exception as e:  # one failed mail must not stop the rest; it is retried on the next run
            failed.append({"key": a["key"], "why": f"{type(e).__name__}: {str(e)[:200]}"})
            continue
        sent.mark(a["key"], to)
        done += 1
    return {"configured": True, "alerts": alerts, "new": len(fresh), "sent": done, "failed": failed}


def _smtp_send(msg: EmailMessage, cfg: dict) -> None:
    with smtplib.SMTP(cfg["host"], cfg["port"], timeout=20) as s:
        s.starttls()
        if cfg.get("user"):
            s.login(cfg["user"], cfg.get("password") or "")
        s.send_message(msg)
