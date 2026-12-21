"""Connections: where this workspace meets other systems, and the true state of each.

Every line says what it carries, the standard it speaks, and one of four states. The state is worked out from this
server's settings and stores, never asserted:

  ready       : built, and usable on this server now
  needs_setup : built, but waits for a setting on this server (the detail names it)
  sandbox     : built, and answered by a labelled simulator here; a real counterpart needs an account
  not_built   : not built yet

Nothing here says a customer's own system is connected. A hospital system, a claims system or a bank is connected
when its owner points it at this server (or gives this server its address); this page can only say what this server
is able to do, and it says so in those words. Values of settings are never returned, only whether they are set.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "data" / "demo" / "interop"
STATES = ("ready", "needs_setup", "sandbox", "not_built")


def _set(*names: str) -> bool:
    return all((os.environ.get(n) or "").strip() for n in names)


def _line(id: str, system: str, carries: str, standard: str, state: str, detail: str, **extra) -> dict:
    assert state in STATES
    return {"id": id, "system": system, "carries": carries, "standard": standard, "state": state, "detail": detail,
            **extra}


def _markets(root: Path) -> set[str]:
    from . import market
    m = market.get(root)["market"]
    return {"US", "IN"} if m == "ALL" else {m}


def _door(root: Path) -> dict:
    """Keys in use and what has come through the inbound door; empty when the store cannot be read."""
    try:
        from .integrations import store_for
        return store_for(str(root)).summary()
    except Exception:  # noqa: BLE001  the page still lists the line; the figures are extra
        return {}


def _documents_in(markets: set[str], door: dict) -> dict:
    from .integrations import DOOR
    who = "Hospital information system (HIS, EMR)" if markets == {"IN"} else "EHR or hospital information system"
    keys, seen = int(door.get("keys_in_use") or 0), int(door.get("messages_total") or 0)
    if keys:
        detail = (f"{keys} sending system{'s hold' if keys != 1 else ' holds'} a key. "
                  + (f"{seen} message{'s' if seen != 1 else ''} received so far, files included." if seen
                     else "No message has arrived yet."))
    else:
        detail = "No sending system has a key yet. Make one below and give it to the system's owner."
    return _line(
        "documents_in", who, "Clinical notes, discharge summaries and reports, sent as messages",
        "HL7 v2 (MDM, ORU), FHIR R4, C-CDA, over HTTPS", "ready" if keys else "needs_setup",
        detail + " Each system posts its documents with its own key; a key can send, ask what became of what it sent, "
                 "and nothing else. Messages arrive over "
                 "HTTPS. A system that can only send HL7 v2 over MLLP sends through a small relay the hospital runs "
                 "in its own network (scripts/integration/mllp_relay.py), or through its interface engine; this "
                 "server does not listen for MLLP itself.", address=f"POST {DOOR}", try_it=True, door=door)


def _files_in(door: dict) -> dict:
    from .integrations import FILE_DOOR
    system = ("A sending system posts them with its key, as it posts documents." if int(door.get("keys_in_use") or 0)
              else "A sending system can post them too, once it has a key.")
    return _line("files_in", "Scans and files", "Bills, discharge summaries, lab reports, identity documents",
                 "PDF, images (scans and photos), Word, text", "ready",
                 f"People upload these on the Cases page. {system} Either way each file is checked, read and filed "
                 "with its patient, and anything uncertain is flagged for a person. A file is filed, not coded.",
                 address=f"POST {FILE_DOOR}")


def _api_in() -> dict:
    return _line("api", "Your own software", "Looking up results and queues from a program", "", "not_built",
                 "A program can send documents (above) and is told the result in the reply. With the same key it "
                 "can ask later what became of the messages it sent (GET /inbound/messages): the present status "
                 "and, once a claim is final, its codes. Finished claims are sent out (Going out). Signing in as a "
                 "program to look anything else up, a queue for example, is not built: the rest is reached on the "
                 "screens, by a signed-in person.")


def _claims_out(root: Path) -> dict:
    ready = _set("BILLING_WEBHOOK_URL", "OUTBOX_SIGNING_SECRET")
    counts: dict = {}
    try:
        from .outbox.outbox import Outbox
        counts = Outbox(Path(root) / "outbox.sqlite").counts()
    except Exception:  # noqa: BLE001  the page still lists the line; the counts are extra
        counts = {}
    waiting = int(counts.get("pending", 0))
    sent = int(counts.get("acknowledged", 0))
    return _line(
        "claims_out", "Your claims or billing system", "A finished claim, when a person sends it, once",
        "HTTPS POST, JSON, signed (HMAC-SHA256); retried, then parked for a person", "ready" if ready else "needs_setup",
        ("A person sends a finished claim from its page, or the end-to-end run does; it goes to the address set on "
         "this server. Claims are not sent by themselves." if ready else
         "No address is set on this server (BILLING_WEBHOOK_URL and OUTBOX_SIGNING_SECRET), so nothing can be sent.")
        + (f" {sent} delivered." if sent else "")
        + (f" {waiting} waiting to go out." if waiting else "")
        + (f" {int(counts['dead'])} could not be delivered and need a person." if counts.get("dead") else ""),
        counts={k: int(v) for k, v in counts.items()})


def _exports(markets: set[str]) -> dict:
    us = "US" in markets
    return _line("claim_files", "Any system that reads standard claim files", "One claim at a time, on request",
                 "FHIR R4 Claim" + (", X12 837P segments" if us else ""), "ready",
                 "A person downloads the file from the finished claim. It carries the codes; the file lists what "
                 "billing still has to add.")


def _email() -> dict:
    ready = _set("SMTP_HOST")
    return _line("email", "Email", "Letters to the hospital and the patient, and alerts to the team",
                 "SMTP", "ready" if ready else "needs_setup",
                 "Letters and alerts go out through the mail server set here." if ready else
                 "No mail server is set (SMTP_HOST): letters and alerts are prepared and shown on screen, and nothing is emailed.")


def _on_call() -> dict:
    ready = _set("ALERT_WEBHOOK_URL") or _set("SMTP_HOST", "ALERT_TO")
    return _line("alerts", "Your on-call channel", "Operational alerts: a paused code family, an altered log, undelivered claims",
                 "Signed webhook (Slack and Teams read it) or email", "ready" if ready else "needs_setup",
                 "Alerts are delivered to the channel set here." if ready else
                 "No channel is set (ALERT_WEBHOOK_URL, or ALERT_TO with a mail server): alerts are only listed on the QA page.")


def _ai() -> dict:
    provider = (os.environ.get("CODINGICT_LLM_PROVIDER") or "").strip().lower()
    if provider == "ollama":
        return _line("ai", "AI second opinion", "The note and the proposed codes, for a second look", "Ollama, on your own servers",
                     "ready", "The second opinion runs on a model you host: note text does not leave your servers.")
    if provider == "openrouter" and _set("OPENROUTER_API_KEY"):
        return _line("ai", "AI second opinion", "The note and the proposed codes, for a second look", "OpenRouter (HTTPS)",
                     "ready", "The second opinion is asked of an outside provider, so note text leaves this server. "
                              "Use it with real patient notes only under an agreement that covers that.")
    if provider == "bedrock" and _set("BEDROCK_MODEL_ID") and (_set("AWS_REGION") or _set("AWS_DEFAULT_REGION")):
        return _line("ai", "AI second opinion", "The note and the proposed codes, for a second look",
                     "Amazon Bedrock, in your AWS account", "ready",
                     "The second opinion runs in your own AWS account and region. Use it with real patient notes only "
                     "once the AWS Business Associate Addendum is accepted for that account.")
    return _line("ai", "AI second opinion", "The note and the proposed codes, for a second look", "Ollama (local), OpenRouter or Amazon Bedrock",
                 "needs_setup", "No provider is set (CODINGICT_LLM_PROVIDER). A flow with the second-opinion step then "
                                "sends every claim to a coder.")


def _india() -> tuple[list[dict], list[dict]]:
    coming = [_line("bank_statement", "Your bank", "Statements, to confirm that payments went through",
                    "CSV statement, pasted or uploaded", "ready",
                    "On the cashless desk: each line is matched to a payment instruction by reference and amount; "
                    "anything unmatched is listed for a person.")]
    going = [
        _line("payment_out", "Your bank or finance system", "Payment instructions after a settlement", "",
              "not_built", "A payment instruction is recorded and listed for finance, who pay it and confirm with the bank "
                           "reference (UTR). There is no connector that pays."),
        _line("nhcx", "National Health Claims Exchange (NHCX) and ABHA", "Claims and pre-authorisations on the national exchange",
              "NHCX FHIR profiles", "not_built",
              "Not built. An ABHA number printed on a document is read and used to file it; there is no ABDM connection."),
    ]
    return coming, going


def _us() -> tuple[list[dict], list[dict]]:
    name = (os.environ.get("RCM_CLEARINGHOUSE") or "sandbox").strip().lower()
    sandbox = name == "sandbox"
    ehr = _set("EHR_FHIR_URL")
    coming = [_line("clearinghouse_in", "Clearinghouse and payers", "Acknowledgements, payments, eligibility and claim status",
                    "X12 999, 277CA, 835, 271, 277", "sandbox" if sandbox else "needs_setup",
                    "Reading these is built and tested. Here they come from a labelled simulator: a real clearinghouse "
                    "needs an account and its implementation guide, and that adapter is not built.")]
    going = [
        _line("clearinghouse_out", "Clearinghouse", "Professional claims, eligibility and status questions",
              "X12 837P, 270, 276", "sandbox" if sandbox else "needs_setup",
              "Claims are built, checked and queued, and a labelled simulator answers. Nothing reaches a real payer "
              "from this server."),
        _line("ehr_out", "EHR billing module", "The coded claim, written back", "FHIR R4 transaction Bundle",
              "ready" if ehr else "needs_setup",
              "Write-backs go to the EHR address set on this server; a time-out is left for a person to check." if ehr else
              "No EHR address is set (EHR_FHIR_URL): write-backs wait in the outbox, visible, until one is."),
    ]
    return coming, going


def overview(root: Path) -> dict:
    """What this server can exchange with other systems, for the workspace's market."""
    markets = _markets(Path(root))
    door = _door(Path(root))
    coming = [_documents_in(markets, door), _files_in(door)]
    going = [_claims_out(Path(root)), _exports(markets)]
    if "IN" in markets:
        c, g = _india()
        coming += c
        going += g
    if "US" in markets:
        c, g = _us()
        coming += c
        going += g
    coming += [_api_in()]
    going += [_email(), _on_call()]
    lines = coming + going + [_ai()]
    return {"markets": sorted(markets), "coming_in": coming, "going_out": going, "inside": [_ai()],
            "counts": {s: sum(1 for x in lines if x["state"] == s) for s in STATES},
            "note": "Each line is this server's own ability, worked out from its settings. A line marked ready does not "
                    "mean your system is connected: that happens when its owner points it here."}


def samples(root: Path | None = None) -> list[dict]:
    """Synthetic messages a person can try the readers on, for the workspace's market. Invented notes, shipped with
    the product."""
    markets = _markets(Path(root)) if root is not None else {"IN", "US"}
    sender = {"IN": "a hospital system", "US": "an EHR"}
    out = []
    for m in sorted(markets):
        for path in sorted(SAMPLES.glob(f"{m.lower()}_*"), key=lambda q: (q.suffix != ".hl7", q.name)):      # HL7 v2 first
            fmt = "hl7v2" if path.suffix == ".hl7" else "fhir"
            label = ("HL7 v2 message (MDM^T02)" if fmt == "hl7v2" else "FHIR R4 Composition") + f" from {sender[m]}"
            out.append({"id": path.name, "label": label + (f" ({'India' if m == 'IN' else 'United States'})" if len(markets) > 1 else ""),
                        "format": fmt, "market": m, "synthetic": True,
                        "text": path.read_bytes().decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")})
    return out
