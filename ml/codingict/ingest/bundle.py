"""A patient bundle: one zip holding every document of one hospital stay, as Indian hospitals without a HIMS send it
(scans, PDFs, Word, Excel bills). Each file goes through the same intake as a single upload; this module opens the
zip safely, decides which patient the bundle is about, and writes one data-quality report for the bundle.

Opening the zip. Only the sizes the archive declares are trusted to be read, and each read stops one byte past the
per-file limit. Refused, without opening anything: more than MAX_FILES files, more than MAX_UNPACKED bytes declared in
all, a damaged zip. Skipped and listed: folders, system files (__MACOSX, .DS_Store, Thumbs.db, hidden files), a zip
inside the zip, an encrypted file, a file over the per-file limit. File names are reduced to their last part, so a
name such as ../../x cannot reach outside anything.

The bundle's patient. Each file's own identity (hospital ID, ABHA, name, admission date) is read as for a single
upload. The bundle's identity is the one most files agree on (ABHA, then hospital ID, then name). A file that names
no patient is filed with the bundle's patient and says so; a file that names another patient is filed by its own
identity, never merged into this one, and the report flags it.

The report is advice for the hospital desk, not a decision: "needs_fixing" lists what blocks a clean claim, "check"
what a person should look at, and nothing in it approves or sends a claim.
"""
from __future__ import annotations

import datetime as dt
import io
import re
import zipfile
from collections import Counter
from pathlib import PurePosixPath

from ..intake import MAX_BYTES, IntakeError
from .assemble import hid_key

MAX_FILES = 80
MAX_BUNDLE_BYTES = 60 * 1024 * 1024          # the zip as uploaded
MAX_UNPACKED = 8 * MAX_BUNDLE_BYTES          # what all its files may declare, unpacked
_SYSTEM = re.compile(r"(^|/)(__MACOSX|\.DS_Store$|Thumbs\.db$|desktop\.ini$)", re.I)

# What an Indian inpatient (cashless or reimbursement) claim file is expected to hold, by document type.
REQUIRED = {"discharge_summary": "discharge summary", "invoice": "final hospital bill"}
EXPECTED = {"authorisation": "pre-authorisation or approval letter", "lab_report": "investigation reports",
            "policy": "policy or e-card copy"}


class BundleError(ValueError):
    """The zip as a whole is refused; nothing in it was read."""


def unpack(data: bytes) -> tuple[list[tuple[str, bytes]], list[dict]]:
    """(files, skipped). files: (name, bytes) in the zip's order; skipped: {name, why}."""
    if len(data) > MAX_BUNDLE_BYTES:
        raise BundleError(f"The zip is larger than {MAX_BUNDLE_BYTES // (1024 * 1024)} MB. Split the patient's documents "
                          "into two zips.")
    if data[:4] != b"PK\x03\x04":
        raise BundleError("This is not a zip file.")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise BundleError("The zip file is damaged and cannot be opened.") from e
    with z:
        infos = [i for i in z.infolist() if not i.is_dir()]
        if len(infos) > MAX_FILES:
            raise BundleError(f"The zip holds {len(infos)} files; one patient's bundle may hold up to {MAX_FILES}.")
        if sum(i.file_size for i in infos) > MAX_UNPACKED:
            raise BundleError(f"The zip unpacks to more than {MAX_UNPACKED // (1024 * 1024)} MB. It was not opened.")
        files, skipped, seen = [], [], Counter()
        for i in infos:
            raw = i.filename.replace("\\", "/")
            base = PurePosixPath(raw).name
            shown = base or raw
            if _SYSTEM.search(raw) or base.startswith("."):
                continue                                  # system clutter: not the hospital's documents, not listed
            if i.flag_bits & 0x1:
                skipped.append({"name": shown, "why": "encrypted: send it without a password"})
                continue
            if base.lower().endswith(".zip"):
                skipped.append({"name": shown, "why": "a zip inside the zip is not opened: put its files in this zip"})
                continue
            if i.file_size > MAX_BYTES:
                skipped.append({"name": shown, "why": f"larger than {MAX_BYTES // (1024 * 1024)} MB"})
                continue
            with z.open(i) as f:
                body = f.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                skipped.append({"name": shown, "why": f"larger than {MAX_BYTES // (1024 * 1024)} MB"})
                continue
            seen[base] += 1
            name = base if seen[base] == 1 else f"{PurePosixPath(base).stem} ({seen[base]}){PurePosixPath(base).suffix}"
            files.append((name, body))
    if not files and not skipped:
        raise BundleError("The zip holds no documents.")
    return files, skipped


# --------------------------------------------------------------------------- the bundle's patient
def _known(ident: dict) -> bool:
    return bool(ident.get("abha") or ident.get("hospital_id") or ident.get("name_key"))


def bundle_identity(idents: list[dict]) -> dict:
    """The identity most files agree on. Each field is the most common value among the files that carry it, taken
    only from files that agree with the chosen key (ABHA, else hospital ID, else name), so one stray file of another
    patient does not lend this bundle its name or number."""
    known = [i for i in idents if _known(i)]
    if not known:
        return {"name": None, "name_key": None, "hospital_id": None, "abha": None, "admission": None}
    norm = {"hospital_id": hid_key}
    for key in ("abha", "hospital_id", "name_key"):
        n = norm.get(key, lambda v: v)
        vals = Counter(n(i[key]) for i in known if i.get(key))
        if vals:
            top = vals.most_common(1)[0][0]
            agree = [i for i in known if i.get(key) and n(i[key]) == top]
            break
    out = {}
    for f in ("name", "name_key", "hospital_id", "abha", "admission"):
        c = Counter(i[f] for i in agree if i.get(f))
        out[f] = c.most_common(1)[0][0] if c else None
    return out


def similar_names(a: str | None, b: str | None) -> bool:
    """The same person written two ways: an initial for a middle name ("ramesh c joshi"), a name left out, a small
    spelling slip. First and last names must still agree."""
    if not a or not b:
        return False
    if a == b:
        return True
    from difflib import SequenceMatcher
    ta, tb = a.split(), b.split()
    if ta[0] == tb[0] and ta[-1] == tb[-1]:
        mid_a, mid_b = ta[1:-1], tb[1:-1]
        if not mid_a or not mid_b or all(any(y.startswith(x) or x.startswith(y) for y in mid_b) for x in mid_a):
            return True
    return SequenceMatcher(None, a, b).ratio() >= 0.9


def differs(ident: dict, patient: dict) -> str | None:
    """Why a file's own identity is another patient's, or None when it is (or may be) this bundle's patient."""
    if ident.get("abha") and patient.get("abha") and ident["abha"] != patient["abha"]:
        return f"ABHA number {ident['abha']}, not {patient['abha']}"
    if ident.get("hospital_id") and patient.get("hospital_id") and hid_key(ident["hospital_id"]) != hid_key(patient["hospital_id"]):
        return f"hospital ID {ident['hospital_id']}, not {patient['hospital_id']}"
    if ident.get("name_key") and patient.get("name_key") and not similar_names(ident["name_key"], patient["name_key"]) \
            and not (ident.get("abha") and ident["abha"] == patient.get("abha")) \
            and not (ident.get("hospital_id") and hid_key(ident["hospital_id"]) == hid_key(patient.get("hospital_id"))):
        return f"patient name '{ident.get('name')}', not '{patient.get('name')}'"
    return None


# --------------------------------------------------------------------------- dates
_DATE = r"(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4})"
_ADMIT = re.compile(r"(?:date of admission|admission date|admitted on|\bdoa\b)\s*[:\-]?\s*" + _DATE, re.I)
_DISCH = re.compile(r"(?:date of discharge|discharge date|discharged on|\bdod\b)\s*[:\-]?\s*" + _DATE, re.I)
_MONTHS = {m: n for n, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_date(s: str | None) -> dt.date | None:
    """Indian order (day first) for numeric dates; None for anything that is not a real date."""
    if not s:
        return None
    s = s.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
            return dt.date.fromisoformat(s)
        m = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", s)
        if m:
            d, mo, y = (int(x) for x in m.groups())
            return dt.date(y + 2000 if y < 100 else y, mo, d)
        m = re.fullmatch(r"(\d{1,2})\s+([A-Za-z]{3,9}),?\s+(\d{4})", s)
        if m and m.group(2)[:3].lower() in _MONTHS:
            return dt.date(int(m.group(3)), _MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
    except ValueError:
        return None
    return None


def _first(rx: re.Pattern, text: str) -> dt.date | None:
    for m in rx.finditer(text or ""):
        d = parse_date(m.group(1))
        if d:
            return d
    return None


# --------------------------------------------------------------------------- the report
def report(entries: list[dict], skipped: list[dict], patient: dict) -> dict:
    """entries: one per file read or refused: {name, type?, reasons[], refused?, other_patient?, duplicate?,
    no_identity?, text?, bill?}. Returns {status, needs_fixing[], check[], documents{}, missing[], expected_missing[]}."""
    fix, check = [], []
    read = [e for e in entries if not e.get("refused")]
    for s in skipped:
        fix.append({"file": s["name"], "issue": f"not read: {s['why']}"})
    for e in entries:
        if e.get("refused"):
            fix.append({"file": e["name"], "issue": f"not read: {e['refused']}"})
    if not _known(patient):
        fix.append({"file": None, "issue": "no patient name, hospital ID or ABHA number was found in any document"})
    for e in read:
        if e.get("other_patient"):
            fix.append({"file": e["name"], "issue": f"belongs to another patient ({e['other_patient']}); filed separately"})
        if e.get("duplicate"):
            check.append({"file": e["name"], "issue": "already filed before; not added again"})
        if e.get("no_identity"):
            check.append({"file": e["name"], "issue": "names no patient; filed with this bundle's patient"})
        for r in e.get("reasons") or []:
            if r.startswith("no malware scanner"):
                continue
            (fix if re.search(r"no readable text|unreadable|confidence under|handwritten", r, re.I) else check).append(
                {"file": e["name"], "issue": r})
        for f in ((e.get("bill") or {}).get("checks") or {}).get("findings") or []:
            check.append({"file": e["name"], "issue": f"bill: {f}"})

    types = Counter(e.get("type") for e in read if not e.get("other_patient"))
    missing = [label for t, label in REQUIRED.items() if not types.get(t)]
    expected_missing = [label for t, label in EXPECTED.items() if not types.get(t)]
    for label in missing:
        fix.append({"file": None, "issue": f"missing: {label}"})
    for label in expected_missing:
        check.append({"file": None, "issue": f"not found: {label} (needed for most insurer claims)"})

    # Dates across the stay: admission and discharge as the documents state them.
    mine = [e for e in read if not e.get("other_patient")]
    admits = {d for e in mine if (d := _first(_ADMIT, e.get("text", "")))}
    dischs = {d for e in mine if (d := _first(_DISCH, e.get("text", "")))}
    if len(admits) > 1:
        fix.append({"file": None, "issue": "documents give different admission dates: "
                    + ", ".join(sorted(d.isoformat() for d in admits))})
    if len(dischs) > 1:
        fix.append({"file": None, "issue": "documents give different discharge dates: "
                    + ", ".join(sorted(d.isoformat() for d in dischs))})
    if admits and dischs and max(dischs) < min(admits):
        fix.append({"file": None, "issue": f"discharge ({max(dischs).isoformat()}) is before admission "
                    f"({min(admits).isoformat()})"})

    return {"status": "needs_fixing" if fix else ("check" if check else "ready"), "needs_fixing": fix, "check": check,
            "documents": dict(types), "missing": missing, "expected_missing": expected_missing,
            "admission": min(admits).isoformat() if admits else None,
            "discharge": max(dischs).isoformat() if dischs else None}
