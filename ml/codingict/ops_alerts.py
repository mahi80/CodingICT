"""Operational alerts (plan §14 alerting; SOC 2 CC7.2-7.4): tell a person when something needs them.

An alert is raised by a key (for example ``assurance.demoted.R07``). While it is open, raising it again only counts the
repeat; nothing is sent twice. It is written to the workspace's tamper-evident log (``<workspace>/alerts/log.jsonl``)
and delivered:

- to ``ALERT_WEBHOOK_URL`` as JSON with a Slack/Teams-compatible ``text`` field, signed with ``ALERT_WEBHOOK_SECRET``
  (HMAC-SHA256 in ``X-CodingICT-Signature``) when that is set;
- by email to ``ALERT_TO`` through the SMTP settings the TPA desk already uses (``SMTP_HOST``, ``ALERT_FROM``...).

Alerts carry ids, counts and rule names only, never note text or patient details. Delivery never raises: a failed
delivery is recorded on the alert. An admin resolves an alert with a note; it can then be raised again.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.request
from email.message import EmailMessage
from pathlib import Path

from .assurance.store import AssuranceStore

SEVERITIES = ("critical", "warning", "info")


def _store(root: Path) -> AssuranceStore:
    return AssuranceStore(root, "alerts", "log.jsonl")


def state(root: Path) -> dict[str, dict]:
    """Current alerts by key, folded from the log."""
    out: dict[str, dict] = {}
    for e in _store(root).entries():
        k = e.get("key")
        if e["kind"] == "raised":
            out[k] = {**{x: e[x] for x in ("key", "severity", "title", "detail", "source")}, "opened": e["at"],
                      "last": e["at"], "count": 1, "open": True, "delivery": e.get("delivery")}
        elif e["kind"] == "repeated" and k in out:
            out[k].update(last=e["at"], count=out[k]["count"] + 1)
        elif e["kind"] == "resolved" and k in out:
            out[k].update(open=False, resolved_by=e.get("by"), resolved_at=e["at"], note=e.get("note"))
    return out


def _http_post(url: str, body: bytes, headers: dict) -> int:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=10) as r:  # an operator-configured https URL
        return r.status


def _smtp(msg: EmailMessage, cfg: dict) -> None:
    from .tpa.alerts import _smtp_send
    _smtp_send(msg, cfg)


def deliver(alert: dict, post=_http_post, mailer=_smtp) -> dict:
    out: dict = {}
    text = f"[CodingICT {alert['severity'].upper()}] {alert['title']}: {alert['detail']}"
    url = os.environ.get("ALERT_WEBHOOK_URL")
    if url:
        body = json.dumps({"text": text, **{k: alert[k] for k in ("key", "severity", "title", "detail", "source")}},
                          sort_keys=True).encode()
        headers = {"Content-Type": "application/json"}
        secret = os.environ.get("ALERT_WEBHOOK_SECRET")
        if secret:
            headers["X-CodingICT-Signature"] = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        try:
            out["webhook"] = post(url, body, headers)
        except Exception as e:  # noqa: BLE001 - recorded, never raised
            out["webhook"] = f"failed: {type(e).__name__}"
    from .tpa.alerts import smtp_settings
    cfg = smtp_settings()
    if cfg and cfg.get("desk"):
        msg = EmailMessage()
        msg["Subject"], msg["From"], msg["To"] = text[:180], cfg["from"], ", ".join(cfg["desk"])
        msg.set_content(f"{text}\n\nSource: {alert['source']}\nKey: {alert['key']}\n\n"
                        "Open the CodingICT admin pages to see details and resolve it.")
        try:
            mailer(msg, cfg)
            out["email"] = "sent"
        except Exception as e:  # noqa: BLE001
            out["email"] = f"failed: {type(e).__name__}"
    return out or {"note": "no channel configured: set ALERT_WEBHOOK_URL, or SMTP_HOST, ALERT_FROM and ALERT_TO"}


def raise_alert(root: Path, key: str, severity: str, title: str, detail: str, source: str,
                post=_http_post, mailer=_smtp) -> dict:
    """Raise or repeat an alert. Returns the alert. Never raises."""
    try:
        if severity not in SEVERITIES:
            severity = "warning"
        now = state(root).get(key)
        if now and now["open"]:
            _store(root).append("repeated", {"key": key})
            return {**now, "count": now["count"] + 1, "repeat": True}
        alert = {"key": key, "severity": severity, "title": title[:200], "detail": detail[:1000], "source": source}
        alert["delivery"] = deliver(alert, post, mailer)
        _store(root).append("raised", alert)
        return {**alert, "open": True, "count": 1}
    except Exception as e:  # noqa: BLE001 - alerting must never take the caller down
        import logging
        logging.getLogger(__name__).error("alert %s could not be recorded: %s", key, type(e).__name__)
        return {"key": key, "error": type(e).__name__}


def resolve(root: Path, key: str, by: str, note: str) -> dict:
    now = state(root).get(key)
    if not now or not now["open"]:
        raise KeyError(key)
    _store(root).append("resolved", {"key": key, "by": by, "note": note[:1000]})
    return state(root)[key]


def check_integrity(root: Path, post=_http_post, mailer=_smtp) -> list[str]:
    """Verify every hash-chained log in this workspace; raise a critical alert for any that was altered."""
    from .assurance import pg
    from .assurance.store import TamperedError
    broken = []
    for folder, name in (("assurance", "log.jsonl"), ("audit", "access.jsonl"), ("alerts", "log.jsonl")):
        in_database = (folder, name) == ("assurance", "log.jsonl") and pg.enabled()
        if not in_database and not (Path(root) / folder / name).exists():
            continue
        try:
            AssuranceStore(root, folder, name).verify()
        except TamperedError as e:
            broken.append(f"{folder}/{name}")
            if folder != "alerts":  # an altered alert log cannot hold its own alert reliably; it is reported instead
                raise_alert(root, f"integrity.{folder}", "critical", f"{folder} log altered", str(e), "integrity",
                            post, mailer)
        except Exception:
            if not in_database:
                raise
            # A database store that cannot be read (not set up, unreachable) is reported by the check below.
    if pg.enabled():
        # The assurance log was moved to PostgreSQL so that the application's role cannot write it. If the server
        # says that is not true (same role, a stray grant, a disabled trigger), someone must know.
        sep = pg.separation()
        if not sep["separated"]:
            raise_alert(root, "assurance.separation", "critical", "Assurance store is not separated from the application",
                        "; ".join(sep["problems"])[:800], "integrity", post, mailer)
    return broken


def worker_failed(root: Path, worker: str, error: Exception) -> dict:
    return raise_alert(root, f"worker.{worker}", "warning", f"{worker} worker failing",
                       f"{type(error).__name__} on {time.strftime('%Y-%m-%d %H:%M')} (UTC server time)", "worker")
