"""C-CDA R2.1 inbound: section narratives (structuredBody) or an inline text body (nonXMLBody).

Parsed with defusedxml, so DTDs, entities and external references are refused. Structured entries are not read as
codes: the narrative is what the provider signed, and coding works from it. The date of service is the
encompassingEncounter's effectiveTime (low, else value), else the document's own effectiveTime; the setting comes from
the encounter's code (ActCode). The payer is the first organisation name in the Payers section (LOINC 48768-6).
"""
from __future__ import annotations

import base64
import binascii

from defusedxml import ElementTree as DET
from defusedxml.common import DefusedXmlException

from . import Inbound, InteropError, iso_date

NS = {"v3": "urn:hl7-org:v3"}
PAYERS = "48768-6"
_CLASS = {"AMB": "outpatient", "VR": "outpatient", "HH": "outpatient", "IMP": "inpatient", "ACUTE": "inpatient",
          "NONAC": "inpatient", "OBSENC": "inpatient", "EMER": "emergency"}


def _text(el) -> str:
    """Narrative block text, keeping paragraphs, list items and table rows on their own lines."""
    out: list[str] = []

    def walk(e):
        tag = e.tag.split("}")[-1]
        if tag in ("paragraph", "item", "tr", "br", "caption") and out and not out[-1].endswith("\n"):
            out.append("\n")
        if e.text:
            out.append(e.text)
        for c in e:
            walk(c)
            if c.tail:
                out.append(c.tail)
        if tag in ("td", "th"):
            out.append(" ")
        if tag in ("paragraph", "item", "tr", "caption"):
            out.append("\n")
    walk(el)
    lines = [" ".join(ln.split()) for ln in "".join(out).splitlines()]
    return "\n".join(ln for ln in lines if ln)


def read(data: bytes) -> Inbound:
    try:
        root = DET.fromstring(data, forbid_dtd=True)
    except DefusedXmlException:
        raise InteropError("the document uses a DTD, entities or external references; these are refused") from None
    except DET.ParseError as e:
        raise InteropError(f"not well-formed XML: {e}") from None
    if root.tag != "{urn:hl7-org:v3}ClinicalDocument":
        raise InteropError("not a CDA ClinicalDocument")
    doc = Inbound(source_format="ccda")
    title = root.find("v3:title", NS)
    code = root.find("v3:code", NS)
    doc.document_type = (title.text.strip() if title is not None and title.text else None) or (
        code.get("displayName") if code is not None else None)
    doc_id = root.find("v3:id", NS)
    if doc_id is not None:
        doc.source_ids["document"] = ":".join(x for x in (doc_id.get("root"), doc_id.get("extension")) if x)

    ee = root.find("v3:componentOf/v3:encompassingEncounter", NS)
    if ee is not None:
        t = ee.find("v3:effectiveTime", NS)
        if t is not None:
            low = t.find("v3:low", NS)
            doc.date_of_service = iso_date((low.get("value") if low is not None else None) or t.get("value"))
        c = ee.find("v3:code", NS)
        cc = (c.get("code") or "").upper() if c is not None else ""
        if cc in _CLASS:
            doc.setting = _CLASS[cc]
        elif cc:
            doc.finding("warning", "ccda.unknown_class", f"encounter code {cc} is not an ActCode class we recognise")
        eid = ee.find("v3:id", NS)
        if eid is not None:
            doc.source_ids["encounter"] = ":".join(x for x in (eid.get("root"), eid.get("extension")) if x)
    if not doc.date_of_service:
        t = root.find("v3:effectiveTime", NS)
        doc.date_of_service = iso_date(t.get("value")) if t is not None else None
        if doc.date_of_service:
            doc.finding("info", "ccda.document_date", "date of service taken from the document date; no encounter")

    body = root.find("v3:component/v3:structuredBody", NS)
    if body is not None:
        for sec in body.iterfind(".//v3:section", NS):
            scode = sec.find("v3:code", NS)
            stitle = sec.find("v3:title", NS)
            narrative = sec.find("v3:text", NS)
            text = _text(narrative) if narrative is not None else ""
            name = stitle.text.strip() if stitle is not None and stitle.text else None
            if scode is not None and scode.get("code") == PAYERS:
                org = sec.find(".//v3:representedOrganization/v3:name", NS)
                if org is None:
                    org = sec.find(".//v3:name", NS)
                if org is not None and org.text and not doc.payer:
                    doc.payer = org.text.strip()[:40]
                continue  # the payer narrative is not clinical text
            if text:
                doc.sections.append({"title": name, "text": text})
    else:
        nx = root.find("v3:component/v3:nonXMLBody/v3:text", NS)
        if nx is None:
            raise InteropError("the document has neither a structuredBody nor a nonXMLBody")
        media = (nx.get("mediaType") or "text/plain").lower()
        raw = (nx.text or "").strip()
        if nx.get("representation") == "B64":
            try:
                raw = base64.b64decode(raw, validate=False).decode("utf-8", errors="replace")
            except (binascii.Error, ValueError):
                raise InteropError("nonXMLBody is not valid base64") from None
        if media.startswith("text/plain"):
            doc.sections.append({"title": doc.document_type, "text": raw.strip()})
        else:
            doc.finding("warning", "ccda.binary_body", f"{media} body is not read here; upload it for OCR")
    return doc
