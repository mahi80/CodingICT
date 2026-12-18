"""FHIR R4 inbound: a Bundle, or a single DocumentReference, Composition or DiagnosticReport.

Note text comes from inline attachments (`data`, base64; text/plain or text/html) and from narrative (`text.div`,
Composition sections). An attachment that only has a `url` is not fetched: that needs the EHR connection (SMART
Backend Services), so it is reported. The date of service comes from the Encounter's period, then the document's
own dates; the setting from Encounter.class; the payer from Coverage.payor.
"""
from __future__ import annotations

import base64
import binascii
import html
import json
import re

from . import Inbound, InteropError, iso_date

_TAGS = re.compile(r"<[^>]+>")
_BLOCK = re.compile(r"</?(p|div|br|li|tr|h[1-6])\b[^>]*>", re.IGNORECASE)
_SPACES = re.compile(r"[ \t]+")
_CLASS = {"AMB": "outpatient", "VR": "outpatient", "HH": "outpatient", "IMP": "inpatient", "ACUTE": "inpatient",
          "NONAC": "inpatient", "OBSENC": "inpatient", "SS": "outpatient", "EMER": "emergency"}
NOTE_TYPES = ("DocumentReference", "Composition", "DiagnosticReport")


def html_text(s: str) -> str:
    s = _BLOCK.sub("\n", s)
    s = html.unescape(_TAGS.sub("", s))
    lines = [_SPACES.sub(" ", ln).strip() for ln in s.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _attachment(att: dict, doc: Inbound, where: str) -> str:
    ctype = str(att.get("contentType") or "").split(";")[0].strip().lower()
    if att.get("data"):
        try:
            raw = base64.b64decode(att["data"], validate=True)
        except (binascii.Error, ValueError):
            doc.finding("error", "fhir.bad_base64", f"{where}: attachment data is not valid base64")
            return ""
        if ctype in ("text/plain", ""):
            return raw.decode("utf-8", errors="replace").strip()
        if ctype in ("text/html", "application/xhtml+xml"):
            return html_text(raw.decode("utf-8", errors="replace"))
        doc.finding("warning", "fhir.binary_attachment",
                    f"{where}: {ctype} attachment is not read here; upload it as a document for OCR")
        return ""
    if att.get("url"):
        doc.finding("warning", "fhir.url_attachment",
                    f"{where}: content is only a URL; fetching it needs the EHR connection, which is not set up")
    return ""


def _note(res: dict, doc: Inbound) -> None:
    rt, rid = res["resourceType"], res.get("id") or "?"
    where = f"{rt}/{rid}"
    doc.source_ids.setdefault("documents", []).append(where)
    title = None
    if rt == "DocumentReference":
        title = (res.get("type") or {}).get("text") or _coding_display(res.get("type"))
        for c in res.get("content") or []:
            t = _attachment(c.get("attachment") or {}, doc, where)
            if t:
                doc.sections.append({"title": title, "text": t})
        doc.date_of_service = doc.date_of_service or iso_date(
            ((res.get("context") or {}).get("period") or {}).get("start") or res.get("date"))
    elif rt == "Composition":
        title = res.get("title")
        for s in res.get("section") or []:
            t = html_text(((s.get("text") or {}).get("div")) or "")
            if t:
                doc.sections.append({"title": s.get("title"), "text": t})
        doc.date_of_service = doc.date_of_service or iso_date(res.get("date"))
    else:  # DiagnosticReport
        title = (res.get("code") or {}).get("text") or _coding_display(res.get("code"))
        for att in res.get("presentedForm") or []:
            t = _attachment(att, doc, where)
            if t:
                doc.sections.append({"title": title, "text": t})
        if res.get("conclusion"):
            doc.sections.append({"title": "Conclusion", "text": str(res["conclusion"]).strip()})
        doc.date_of_service = doc.date_of_service or iso_date(res.get("effectiveDateTime"))
    if not any(s["text"] for s in doc.sections):
        narrative = html_text(((res.get("text") or {}).get("div")) or "")
        if narrative:
            doc.sections.append({"title": title, "text": narrative})
    doc.document_type = doc.document_type or title


def _coding_display(cc: dict | None) -> str | None:
    for c in (cc or {}).get("coding") or []:
        if c.get("display"):
            return c["display"]
    return None


def read(data: bytes) -> Inbound:
    try:
        res = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise InteropError(f"not valid FHIR JSON: {e.__class__.__name__}") from None
    if not isinstance(res, dict) or "resourceType" not in res:
        raise InteropError("not a FHIR resource (no resourceType)")
    doc = Inbound(source_format="fhir")
    if res["resourceType"] == "Bundle":
        resources = [e.get("resource") for e in res.get("entry") or [] if isinstance(e, dict)]
        resources = [r for r in resources if isinstance(r, dict) and r.get("resourceType")]
        doc.source_ids["bundle"] = res.get("id")
    else:
        resources = [res]
    notes = [r for r in resources if r["resourceType"] in NOTE_TYPES]
    if not notes:
        raise InteropError("no DocumentReference, Composition or DiagnosticReport with a note")

    for enc in (r for r in resources if r["resourceType"] == "Encounter"):
        doc.source_ids["encounter"] = f"Encounter/{enc.get('id') or '?'}"
        cls = enc.get("class") or {}
        code = str(cls.get("code") if isinstance(cls, dict) else "").upper()
        doc.setting = _CLASS.get(code, doc.setting)
        if code and code not in _CLASS:
            doc.finding("warning", "fhir.unknown_class", f"Encounter class {code} is not recognised")
        doc.date_of_service = iso_date((enc.get("period") or {}).get("start")) or doc.date_of_service
        break
    for cov in (r for r in resources if r["resourceType"] == "Coverage"):
        for p in cov.get("payor") or []:
            if p.get("display"):
                doc.payer = str(p["display"])[:40]
                break
        if doc.payer:
            break
    if not doc.payer:
        orgs = {f"Organization/{r.get('id')}": r.get("name") for r in resources if r["resourceType"] == "Organization"}
        for cov in (r for r in resources if r["resourceType"] == "Coverage"):
            for p in cov.get("payor") or []:
                if orgs.get(p.get("reference")):
                    doc.payer = str(orgs[p["reference"]])[:40]
    for r in notes:
        _note(r, doc)
    return doc
