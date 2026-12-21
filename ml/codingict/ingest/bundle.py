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
    return bool(ident.get("abha") or ident.get("abha_address") or ident.get("hospital_id") or ident.get("name_key"))


def bundle_identity(idents: list[dict]) -> dict:
    """The identity most files agree on. Each field is the most common value among the files that carry it, taken
    only from files that agree with the chosen key (ABHA, else hospital ID, else name), so one stray file of another
    patient does not lend this bundle its name or number."""
    known = [i for i in idents if _known(i)]
    if not known:
        return {"name": None, "name_key": None, "hospital_id": None, "abha": None, "abha_address": None, "admission": None}
    norm = {"hospital_id": hid_key}
    for key in ("abha", "hospital_id", "name_key"):
        n = norm.get(key, lambda v: v)
        vals = Counter(n(i[key]) for i in known if i.get(key))
        if vals:
            top = vals.most_common(1)[0][0]
            agree = [i for i in known if i.get(key) and n(i[key]) == top]
            break
    out = {}
    for f in ("name", "name_key", "hospital_id", "abha", "abha_address", "admission"):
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


# --------------------------------------------------------------------------- room rent and the approved amount
_MONEY = r"(?:rs\.?|₹|inr)?\s*(\d[\d,]*(?:\.\d{1,2})?)"
_LIMIT = re.compile(r"(?:room\s*(?:rent|charges?)[^\n]{0,60}?(?:limit|capping|capped|cap\b|eligib\w*|up\s*to|max(?:imum)?|"
                    r"not\s+exceeding)|(?:eligible|entitled|allowed|admissible)\s+room\s*(?:rent|charges?))[^\n\d]{0,25}"
                    + _MONEY, re.I)
_APPROVED = re.compile(r"(?:approved|authori[sz]ed|sanctioned)\s+amount\s*[:\-]?\s*" + _MONEY, re.I)
_PENDING = re.compile(r"enhancement[^\n]{0,80}\bpending\b|\bpending\b[^\n]{0,40}enhancement", re.I)
_ROOM_LINE = re.compile(r"room\s*rent|room\s*charges?|bed\s*charges?|ward\s*charges?", re.I)
_NOT_ROOM = re.compile(r"\b(icu|iccu|nicu|picu|hdu|nursing)\b", re.I)
_DAYS_IN = re.compile(r"\b(\d{1,3})\s*(?:days?|nights?)\b", re.I)


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def room_limit(texts: list[str]) -> float | None:
    """The room rent a day the insurer allows, as a pre-authorisation or policy states it ("room rent limit 4,000
    per day"). A limit stated as a share of the sum insured is not worked out here."""
    for t in texts:
        for m in _LIMIT.finditer(t or ""):
            after = (t[m.end():m.end() + 6] or "").lstrip()
            if after.startswith("%"):
                continue
            v = _num(m.group(1))
            if v >= 100:
                return v
    return None


def approved_amount(texts: list[str]) -> float | None:
    for t in texts:
        m = _APPROVED.search(t or "")
        if m:
            return _num(m.group(1))
    return None


def room_rent(items: list[dict], stay_days: int | None) -> dict | None:
    """Room rent a day from the bill's room lines (not ICU or nursing): the rate a line states as quantity and rate
    columns, else its amount over the days it names, else over the nights of the stay."""
    rates = []
    for it in items or []:
        desc, amt = it.get("description") or "", float(it.get("amount") or 0)
        if not _ROOM_LINE.search(desc) or _NOT_ROOM.search(desc) or amt <= 0:
            continue
        cols = [_num(c) for c in re.findall(r"(?<![\w.])(\d[\d,]*(?:\.\d{1,2})?)(?![\w.])", desc.split("|", 1)[1])] \
            if "|" in desc else []
        if len(cols) >= 2 and cols[-2] >= 1 and abs(cols[-2] * cols[-1] - amt) <= 1:
            rates.append((cols[-1], int(cols[-2]), desc.split("|")[0].strip()))
            continue
        m = _DAYS_IN.search(desc)
        days = int(m.group(1)) if m else stay_days
        if days:
            rates.append((round(amt / days, 2), days, desc.split("|")[0].strip()))
    if not rates:
        return None
    per_day, days, line = max(rates)
    return {"per_day": per_day, "days": days, "line": line}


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

    # Money the insurer is likely to hold back: room rent above the pre-authorised limit, and a bill above the
    # approved amount. Advice for the desk before discharge; the insurer's own rules decide.
    money = []
    texts = [e.get("text", "") for e in mine]
    bills = [e["bill"] for e in mine if e.get("type") == "invoice" and e.get("bill")]
    stay = (max(dischs) - min(admits)).days if admits and dischs and max(dischs) >= min(admits) else None
    limit = room_limit([e.get("text", "") for e in mine if e.get("type") in ("authorisation", "policy")] + texts)
    room = room_rent([it for b in bills for it in b.get("items") or []], max(stay, 1) if stay is not None else None)
    if limit and room and room["per_day"] > limit + 0.5:
        over = (room["per_day"] - limit) * room["days"]
        share = 1 - limit / room["per_day"]
        money.append({"kind": "room_rent", "limit": limit, "billed_per_day": room["per_day"], "days": room["days"],
                      "excess": round(over, 2), "proportion": round(share, 4)})
        check.append({"file": None, "issue": f"room rent {room['per_day']:,.0f} a day is above the pre-authorised limit of "
                      f"{limit:,.0f} a day: about {over:,.0f} over {room['days']} days may be disallowed, and a policy with "
                      f"proportionate deduction may cut room-linked charges (consultation, nursing, procedures) by about "
                      f"{share:.0%} as well"})
    approved = approved_amount([e.get("text", "") for e in mine if e.get("type") == "authorisation"])
    billed = max((b.get("bill_total") or 0 for b in bills), default=0)
    if approved and billed > approved + 0.5:
        pending = any(_PENDING.search(t or "") for t in texts)
        money.append({"kind": "over_approved", "approved": approved, "bill_total": billed, "gap": round(billed - approved, 2),
                      "enhancement_pending": pending})
        check.append({"file": None, "issue": f"bill total {billed:,.0f} is {billed - approved:,.0f} above the approved "
                      f"amount {approved:,.0f}" + ("; an enhancement is pending, so wait for it before discharge"
                                                   if pending else "; ask the insurer for an enhancement before discharge")})

    return {"status": "needs_fixing" if fix else ("check" if check else "ready"), "needs_fixing": fix, "check": check,
            "money": money, "documents": dict(types), "missing": missing, "expected_missing": expected_missing,
            "admission": min(admits).isoformat() if admits else None,
            "discharge": max(dischs).isoformat() if dischs else None}
