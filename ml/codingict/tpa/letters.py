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


def send(claims, cid: str, kind: str, actor: str, to: str | None = None, mailer=None, settings: dict | None = None) -> dict:
    from .claims import ClaimError
    c = claims.get(cid)
    try:
        letter = compose(claims, c, kind)
        addr = recipient(c, to)
    except ValueError as e:
        raise ClaimError(str(e))
    cfg = settings if settings is not None else smtp_settings()
    if cfg is None:
        raise ClaimError("email is not set up on the server (SMTP_HOST and ALERT_FROM); the letter was not sent")
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = cfg["from"], addr, letter["subject"]
    msg.set_content(letter["text"])
    (mailer or _smtp_send)(msg, cfg)
    claims.record(cid, "LetterSent", actor, {"letter": kind, "to": addr, "subject": letter["subject"]})
    return {**claims.get(cid), "letter": {"text": letter["text"], "remind_on": ""}, "sent_to": addr}
