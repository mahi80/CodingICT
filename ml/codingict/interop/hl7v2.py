"""HL7 v2 inbound: MDM (T02, T04, T06, T08, T10) and ORU^R01 messages carrying a note in OBX text segments.

Delimiters come from MSH. Text OBX values (TX, FT, ST) are joined in order, with HL7 escapes decoded and FT
line breaks kept. The setting is PV1-2 (patient class), the date of service PV1-44, else TXA-4, else OBR-7, and the
payer IN1-4 (insurance company name). Encapsulated data (ED) is reported, not decoded.
"""
from __future__ import annotations

import re

from . import Inbound, InteropError, iso_date

_CLASS = {"O": "outpatient", "R": "outpatient", "P": "outpatient", "I": "inpatient", "E": "emergency"}
_SUPPORTED = {("MDM", t) for t in ("T02", "T04", "T06", "T08", "T10")} | {("ORU", "R01")}


def _unescape(s: str, enc: dict) -> str:
    esc = re.escape(enc["esc"])
    table = {"F": enc["field"], "S": enc["comp"], "T": enc["sub"], "R": enc["rep"], "E": enc["esc"], ".br": "\n"}
    s = re.sub(esc + r"(\.br|[FSTRE])" + esc, lambda m: table[m.group(1)], s)
    return re.sub(esc + r"[^" + esc + r"]*" + esc, "", s)  # formatting escapes we don't render (\H\, \N\, \Xhh\)


def read(data: bytes) -> Inbound:
    text = data.decode("utf-8", errors="replace").lstrip("\ufeff")
    segs = [s for s in re.split(r"\r\n|\r|\n", text) if s.strip()]
    if not segs or not segs[0].startswith("MSH") or len(segs[0]) < 8:
        raise InteropError("not an HL7 v2 message (no MSH segment)")
    f = segs[0][3]
    enc_chars = segs[0][4:8]
    enc = {"field": f, "comp": enc_chars[0], "rep": enc_chars[1], "esc": enc_chars[2], "sub": enc_chars[3]}

    def fields(seg: str) -> list[str]:
        parts = seg.split(f)
        return [parts[0], f, *parts[1:]] if parts[0] == "MSH" else parts  # MSH-1 is the separator itself

    def get(seg_fields: list[str], i: int, comp: int = 1) -> str:
        if i >= len(seg_fields):
            return ""
        c = seg_fields[i].split(enc["rep"])[0].split(enc["comp"])
        return c[comp - 1] if comp - 1 < len(c) else ""

    msh = fields(segs[0])
    mtype = (get(msh, 9, 1), get(msh, 9, 2))
    doc = Inbound(source_format="hl7v2", document_type=f"{mtype[0]}^{mtype[1]}")
    doc.source_ids["message_control_id"] = get(msh, 10)
    if mtype not in _SUPPORTED:
        raise InteropError(f"{mtype[0]}^{mtype[1]} carries no note; send MDM^T02 or ORU^R01")

    lines: list[str] = []
    title = None
    dates: dict[str, str | None] = {}
    for seg in segs[1:]:
        fs = fields(seg)
        name = fs[0]
        if name == "PV1":
            pc = get(fs, 2).upper()
            if pc in _CLASS:
                doc.setting = _CLASS[pc]
            elif pc:
                doc.finding("warning", "hl7.unknown_class", f"PV1-2 patient class {pc} is not recognised")
            dates["pv1"] = iso_date(get(fs, 44))
            if get(fs, 19):
                doc.source_ids["visit_number"] = get(fs, 19)
        elif name == "TXA":
            title = title or get(fs, 2, 2) or get(fs, 2, 1) or None
            dates["txa"] = iso_date(get(fs, 4))
            doc.source_ids.setdefault("documents", []).append(get(fs, 12) or "TXA")
        elif name == "OBR":
            title = title or get(fs, 4, 2) or None
            dates["obr"] = iso_date(get(fs, 7))
        elif name == "IN1" and not doc.payer:
            doc.payer = get(fs, 4)[:40] or None
        elif name == "OBX":
            vtype = get(fs, 2)
            raw = fs[5] if len(fs) > 5 else ""
            if vtype in ("TX", "FT", "ST", "CE", "CWE") and raw:
                values = raw.split(enc["rep"])
                if vtype in ("CE", "CWE"):
                    values = [v.split(enc["comp"])[1] if enc["comp"] in v else v for v in values]
                lines.extend(_unescape(v, enc) for v in values)
            elif vtype == "ED":
                doc.finding("warning", "hl7.encapsulated", "OBX with encapsulated data (ED) is not decoded; upload "
                            "the document itself for OCR")
    doc.date_of_service = dates.get("pv1") or dates.get("txa") or dates.get("obr")
    doc.document_type = title or doc.document_type
    body = "\n".join(lines).strip()
    if body:
        doc.sections.append({"title": None, "text": body})
    else:
        doc.finding("error", "hl7.no_text", "the message has no text OBX segments")
    return doc
