"""Inbound clinical documents from EHRs (M13): FHIR R4, HL7 v2 and C-CDA, each read into one `Inbound` shape.

Only what coding needs is kept: the note text, the date of service, the setting, the payer and the source's own
identifiers. Patient demographics are not copied. Every reader is a pure function over bytes or a parsed object; none
fetches a URL. What a reader could not find goes in `unresolved`, and anything odd goes in `findings`, so a person
sees why a document was not coded rather than getting a guess.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

MAX_BYTES = 2_000_000

# The setting, from the source's own class code. Inpatient and emergency are not supported for coding (see
# intelligence/intent.py), so a document with either is routed to a person.
SETTINGS = {"outpatient", "inpatient", "emergency", "unknown"}


class InteropError(ValueError):
    """The document cannot be read at all (wrong format, too large, malformed)."""


@dataclass
class Inbound:
    source_format: str
    note_text: str = ""
    date_of_service: str | None = None
    setting: str = "unknown"
    payer: str | None = None
    document_type: str | None = None
    source_ids: dict = field(default_factory=dict)
    sections: list[dict] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)

    def finding(self, severity: str, fid: str, message: str) -> None:
        self.findings.append({"severity": severity, "id": fid, "message": message})

    def finish(self) -> Inbound:
        self.note_text = "\n\n".join(
            (f"{s['title']}:\n{s['text']}" if s.get("title") else s["text"]) for s in self.sections if s["text"]
        ).strip() or self.note_text.strip()
        for k, label in (("note_text", "note text"), ("date_of_service", "date of service"), ("payer", "payer")):
            if not getattr(self, k) and label not in self.unresolved:
                self.unresolved.append(label)
        if self.setting == "unknown" and "setting" not in self.unresolved:
            self.unresolved.append("setting")
        return self

    def to_dict(self) -> dict:
        return asdict(self)


def iso_date(value: str | None) -> str | None:
    """YYYY-MM-DD from FHIR dateTime, HL7 v2 TS (YYYYMMDD[HHMM...]) or CDA TS; None if it is not a full date."""
    if not value:
        return None
    v = str(value).strip()
    if len(v) >= 10 and v[4] == "-" and v[7] == "-" and v[:4].isdigit() and v[5:7].isdigit() and v[8:10].isdigit():
        return v[:10]
    if len(v) >= 8 and v[:8].isdigit():
        return f"{v[:4]}-{v[4:6]}-{v[6:8]}"
    return None


def detect(data: bytes) -> str:
    """'fhir', 'hl7v2' or 'ccda' from the content, not the file name."""
    head = data[:4096].lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith(b"MSH"):
        return "hl7v2"
    if head.startswith(b"{"):
        return "fhir"
    if head.startswith(b"<") and b"ClinicalDocument" in data[:20000]:
        return "ccda"
    raise InteropError("not a FHIR JSON resource, an HL7 v2 message or a C-CDA document")


def read(data: bytes, fmt: str | None = None) -> Inbound:
    if len(data) > MAX_BYTES:
        raise InteropError(f"document is larger than {MAX_BYTES // 1_000_000} MB")
    fmt = fmt or detect(data)
    if fmt == "fhir":
        from .fhir_in import read as r
    elif fmt == "hl7v2":
        from .hl7v2 import read as r
    elif fmt == "ccda":
        from .ccda import read as r
    else:
        raise InteropError(f"unknown format {fmt!r}")
    return r(data).finish()
