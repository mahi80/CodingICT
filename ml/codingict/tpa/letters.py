"""Send claim letters by email to the hospital or patient: denial, settlement, payment advice, missing documents.

Uses the same SMTP settings as the alerts. Every send is an event on the claim (what, to whom, when); a letter that
cannot be sent is not recorded as sent.
"""
from __future__ import annotations

import re
from email.message import EmailMessage

from . import documents
from .alerts import _smtp_send, smtp_settings

KINDS = ("denial", "settlement", "payment_advice", "missing_documents")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def compose(claims, c: dict, kind: str) -> dict:
    from .claims import payment_advice, settlement_letter
    import datetime as dt
    if kind == "denial":
        if c["state"] not in ("denied", "denied_final", "appeal"):
            raise ValueError("the claim is not denied")
        return {"subject": f"Claim {c['id']}: decision", "text": claims.denial_letter(c["id"])["text"]}
    if kind == "settlement":
        if c.get("settled_amount") is None:
            raise ValueError("the claim is not settled yet")
        return {"subject": f"Claim {c['id']}: settlement", "text": settlement_letter(c)}
    if kind == "payment_advice":
        if c["state"] != "paid":
            raise ValueError("there is no confirmed payment yet")
        return {"subject": f"Claim {c['id']}: payment advice", "text": payment_advice(c)}
    if kind == "missing_documents":
        missing = c["documents"]["missing"]
        if not missing:
            raise ValueError("nothing is missing from the claim file")
        return {"subject": f"Claim {c['id']}: documents needed",
                "text": documents.letter(c, missing, dt.date.fromtimestamp(claims.now()))["text"]}
    raise ValueError(f"letter kind must be one of {KINDS}")


def recipient(c: dict, to: str | None) -> str:
    to = (to or "").strip()
    if to in ("", "hospital"):
        to = c.get("hospital_email") or ""
    elif to == "patient":
        to = c.get("patient_email") or ""
    if not _EMAIL.match(to):
        raise ValueError("no email address for this recipient: add the hospital or patient email to the claim first")
    return to


def email_sender(settings: dict | None = None, mailer=None):
    """The outbox sender for kind 'email'; None when email is not set up (messages then wait in the queue)."""
    cfg = settings if settings is not None else smtp_settings()
    if cfg is None:
        return None

    def _send(payload: dict) -> None:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = cfg["from"], payload["to"], payload["subject"]
        msg["Message-ID"] = f"<{payload['key']}@codingict>"
        msg.set_content(payload["text"])
        (mailer or _smtp_send)(msg, cfg)
    return _send


def send(claims, cid: str, kind: str, actor: str, to: str | None = None, mailer=None, settings: dict | None = None) -> dict:
    """Queue the letter in the claim's own database (with an event), then try to send it straight away.
    If email is not set up the letter waits in the queue and goes out once it is."""
    import hashlib
    from .claims import ClaimError
    c = claims.get(cid)
    try:
        letter = compose(claims, c, kind)
        addr = recipient(c, to)
    except ValueError as e:
        raise ClaimError(str(e))
    key = f"{cid}:{kind}:{addr}:{hashlib.sha256(letter['text'].encode()).hexdigest()[:12]}"
    claims.enqueue(cid, "email", {"to": addr, "subject": letter["subject"], "text": letter["text"], "letter": kind, "key": key},
                   key, ("LetterQueued", actor, {"letter": kind, "to": addr, "subject": letter["subject"]}))
    sender = email_sender(settings, mailer)
    result = claims.dispatch({"email": sender} if sender else {})
    status = next(m["status"] for m in claims.outbox() if m["id"] == key)
    return {**claims.get(cid), "letter": {"text": letter["text"], "remind_on": ""}, "sent_to": addr, "status": status,
            "note": None if sender else "Email is not set up on the server yet; the letter is queued and goes out once it is.",
            "dispatch": result}
