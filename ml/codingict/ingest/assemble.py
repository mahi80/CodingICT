"""Encounter assembly: put every document of one hospital visit into one case, and split a scan holding several patients.

Identity comes only from what the pages say (UHID / MRN / IP number, ABHA number, name, admission date). Matching rules:
  1. same ABHA number or same hospital ID (UHID/MRN/IP no.)            -> same case
  2. otherwise same name and admission dates no more than 1 day apart -> same case, marked "matched by name and date"
  3. an ID match whose name disagrees                                 -> attached, but the case is flagged for a person
  4. the same file (same SHA-256) twice                                -> not attached again; reported as a duplicate
Nothing is merged silently on a guess: a document with no identity at all opens its own case and is flagged.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
import uuid
from pathlib import Path

from ..db import DB, tenant_of

_NAME = re.compile(r"(?:patient(?:'s)?\s*name|name of (?:the )?patient|pt\.?\s*name|^name)\s*[:\-]\s*(?:mrs\.?|mr\.?|ms\.?|master|baby)?\s*([A-Za-z][A-Za-z .']{1,60}?)\s*(?:$|\||,|\s{2,}|age\b|uhid\b|mrn\b|ip\b|sex\b|gender\b)", re.I | re.M)
_HID = re.compile(r"\b(?:uhid|mrn|mr\s*no|ip\s*no|ipd\s*no|reg(?:istration)?\s*no|hospital\s*id|patient\s*id)\.?\s*[:\-#]?\s*([A-Z0-9][A-Z0-9/\-]{3,24})", re.I)
_ABHA = re.compile(r"\b(\d{2}-\d{4}-\d{4}-\d{4})\b")
# ABHA numbers are random 14-digit numbers with no public check digit, so only the shape is checked. Written with
# dashes anywhere; with spaces ("70 7463 2446 5247") or run together only after an ABHA / health ID label.
_ABHA_LABELLED = re.compile(r"(?:abha|health\s*id|आभा)(?:\s*(?:no\.?|number|id|nos?))?\s*[:\-#]?\s*"
                            r"(\d{2}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4})(?!\d)", re.I)
ABHA_ADDRESS = re.compile(r"\b([A-Za-z0-9][A-Za-z0-9._]{2,31}@(?:abdm|sbx))\b", re.I)


def abha_number(text: str) -> str | None:
    """The ABHA number in the text, as XX-XXXX-XXXX-XXXX, or None."""
    m = _ABHA.search(text or "") or _ABHA_LABELLED.search(text or "")
    if not m:
        return None
    d = re.sub(r"\D", "", m.group(1))
    return f"{d[:2]}-{d[2:6]}-{d[6:10]}-{d[10:]}" if len(d) == 14 else None


def valid_abha_number(v: str | None) -> bool:
    return bool(v) and bool(re.fullmatch(r"\d{14}", re.sub(r"[ -]", "", v)))


def valid_abha_address(v: str | None) -> bool:
    return bool(v) and bool(ABHA_ADDRESS.fullmatch(v.strip()))
_DATE = r"(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]{3,9},?\s+\d{4})"
_ADM = re.compile(r"(?:date of admission|admission date|admitted on|doa|date of service|visit date|dos)\s*[:\-]?\s*" + _DATE, re.I)


def _date(s: str | None) -> str | None:
    if not s:
        return None
    s = s.strip().replace(",", "")
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y", "%Y-%m-%d", "%d %B %Y", "%d %b %Y"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _norm_name(n: str | None) -> str | None:
    if not n:
        return None
    n = re.sub(r"[^a-z ]", " ", n.lower())
    n = re.sub(r"\b(mr|mrs|ms|master|baby|dr|shri|smt)\b", " ", n)
    n = " ".join(n.split())
    return n or None


_HI_NAME = re.compile(r"(?:रोगी|मरीज़?)\s*का\s*नाम\s*[:\-]\s*([^\n|,]{2,60})")
_HI_ADM = re.compile(r"भर्ती\s*(?:की)?\s*(?:तिथि|तारीख)\s*[:\-]?\s*" + _DATE)
_HI_HID = re.compile(r"(?:यूएचआईडी|पंजीकरण\s*संख्या|आईपी\s*नंबर)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9/\-]{3,24})", re.I)


def identity(text: str) -> dict:
    """Patient identity from English or Hindi labels (patient name, hospital ID, ABHA, admission date)."""
    hi_name = _HI_NAME.search(text)
    name = _NAME.search(text) or hi_name
    hid = _HID.search(text) or _HI_HID.search(text)
    abha = abha_number(text)
    addr = ABHA_ADDRESS.search(text or "")
    addr = addr.group(1).lower() if addr else None
    adm = _ADM.search(text) or _HI_ADM.search(text)
    if name is hi_name and hi_name:
        n = hi_name.group(1).strip()
        return {"name": n, "name_key": " ".join(n.split()).lower(), "hospital_id": hid.group(1).upper() if hid else None,
                "abha": abha, "abha_address": addr, "admission": _date(adm.group(1)) if adm else None}
    hid = _HID.search(text)
    adm = _ADM.search(text)
    return {"name": name.group(1).strip() if name else None, "name_key": _norm_name(name.group(1)) if name else None,
            "hospital_id": hid.group(1).upper() if hid else None, "abha": abha, "abha_address": addr,
            "admission": _date(adm.group(1)) if adm else None}


def page_texts(text: str, blocks: list[dict]) -> list[str]:
    """Rebuild each page's text from the layout blocks; one page if there are no blocks or page numbers."""
    pages: dict[int, list[tuple[int, int]]] = {}
    for b in blocks or []:
        if b.get("page") is not None and b.get("start") is not None:
            pages.setdefault(int(b["page"]), []).append((b["start"], b["end"]))
    if len(pages) < 2:
        return [p for p in text.split("\f")] if "\f" in text else [text]
    return [text[min(s for s, _ in spans):max(e for _, e in spans)] for _, spans in sorted(pages.items())]


def split(pages: list[str]) -> list[dict]:
    """Group consecutive pages by patient. A page with no identity stays with the page before it."""
    segs: list[dict] = []
    for i, t in enumerate(pages, start=1):
        ident = identity(t)
        known = ident["hospital_id"] or ident["abha"] or ident.get("abha_address") or ident["name_key"]
        if segs and (not known or _same(segs[-1]["identity"], ident)[0]):
            segs[-1]["pages"].append(i)
            for k, v in ident.items():
                segs[-1]["identity"][k] = segs[-1]["identity"].get(k) or v
            continue
        segs.append({"pages": [i], "identity": ident})
    return segs


def _days(a: str | None, b: str | None) -> int | None:
    if not a or not b:
        return None
    return abs((dt.date.fromisoformat(a) - dt.date.fromisoformat(b)).days)


def hid_key(v: str | None) -> str:
    """A hospital ID as compared: letters and digits only, so DH-000123, DH000123 and dh/000123 are one ID, as a
    desk typing it on different forms means them to be."""
    return re.sub(r"[^A-Z0-9]", "", (v or "").upper())


def _same(case: dict, ident: dict) -> tuple[bool, str | None, bool]:
    """(match, how, conflict)"""
    if ident.get("abha_address") and ident["abha_address"] == case.get("abha_address"):
        return True, "ABHA address", False
    if ident.get("abha") and ident["abha"] == case.get("abha"):
        return True, "ABHA number", bool(ident.get("name_key") and case.get("name_key") and ident["name_key"] != case["name_key"])
    if ident.get("hospital_id") and hid_key(ident["hospital_id"]) == hid_key(case.get("hospital_id")):
        return True, "hospital ID", bool(ident.get("name_key") and case.get("name_key") and ident["name_key"] != case["name_key"])
    if ident.get("name_key") and ident["name_key"] == case.get("name_key"):
        d = _days(ident.get("admission"), case.get("admission"))
        if d is not None and d <= 1:
            return True, "name and admission date", False
        if d is None and not (ident.get("hospital_id") and case.get("hospital_id")):
            return False, None, False
    return False, None, False


class Cases:
    def __init__(self, path: Path):
        self.lock = threading.Lock()
        # PostgreSQL when DATABASE_URL is set (the workspace's old cases.sqlite is carried over once), else the file.
        self.db = DB(Path(path), tenant=tenant_of(Path(path).parent))
        self.t = "intake_cases" if self.db.kind == "postgres" else "cases"
        self.db.store_table(self.t, "id TEXT NOT NULL, created REAL, body TEXT", key="id")
        self.db.adopt_sqlite(Path(path), "intake_cases", {self.t: ("cases", ("id", "created", "body"))})

    def _all(self, ex=None) -> list[dict]:
        rows = (ex or self.db).execute(f"SELECT body FROM {self.t} ORDER BY created DESC").fetchall()
        return [json.loads(b) for (b,) in rows]

    def _save(self, c: dict, ex) -> None:
        ex.execute(f"INSERT INTO {self.t} (id, created, body) VALUES (?,?,?) "
                   f"ON CONFLICT({self.db.key('id')}) DO UPDATE SET body=excluded.body",
                   (c["id"], c["created"], json.dumps(c)))

    def list(self) -> list[dict]:
        return [{k: c.get(k) for k in ("id", "created", "patient", "hospital_id", "abha", "abha_address", "admission", "flags")}
                | {"documents": len(c["documents"])} for c in self._all()]

    def get(self, cid: str, ex=None) -> dict:
        r = (ex or self.db).execute(f"SELECT body FROM {self.t} WHERE id=?", (cid,)).fetchone()
        if not r:
            raise LookupError(f"no case {cid}")
        return json.loads(r[0])

    def attach(self, doc: dict, ident: dict) -> dict:
        """doc: {sha256, filename, type, pages?}. Returns {case, how, duplicate, conflict, new}."""
        # One transaction, and one attach at a time per workspace (in every process): the cases are read, one is chosen
        # and it is saved, without another upload changing them in between.
        with self.lock, self.db.transaction() as tx:
            tx.lock("intake_cases")
            cases = self._all(tx)
            for c in cases:
                if any(d["sha256"] == doc["sha256"] and d.get("pages") == doc.get("pages") for d in c["documents"]):
                    return {"case": c, "how": "same file", "duplicate": True, "conflict": False, "new": False}
            for c in cases:
                ok, how, conflict = _same(c, ident)
                if ok:
                    c["documents"].append({**doc, "at": time.time(), "matched_by": how, "identity": ident})
                    for k in ("hospital_id", "abha", "abha_address", "admission", "name_key"):
                        c[k] = c.get(k) or ident.get(k)
                    c["patient"] = c.get("patient") or ident.get("name")
                    if conflict:
                        c["flags"].append(f"{doc['filename']}: same {how} but the name reads '{ident.get('name')}', not "
                                          f"'{c['patient']}'. Check before coding.")
                    self._save(c, tx)
                    return {"case": c, "how": how, "duplicate": False, "conflict": conflict, "new": False}
            flags = [] if (ident.get("hospital_id") or ident.get("abha") or ident.get("name_key")) else \
                [f"{doc['filename']}: no patient name or ID found; attach it to the right case by hand."]
            c = {"id": f"case-{uuid.uuid4().hex[:10]}", "created": time.time(), "patient": ident.get("name"),
                 "name_key": ident.get("name_key"), "hospital_id": ident.get("hospital_id"), "abha": ident.get("abha"), "abha_address": ident.get("abha_address"),
                 "admission": ident.get("admission"), "flags": flags,
                 "documents": [{**doc, "at": time.time(), "matched_by": "new case", "identity": ident}]}
            self._save(c, tx)
            return {"case": c, "how": "new case", "duplicate": False, "conflict": False, "new": True}

    def attach_to(self, cid: str, doc: dict, ident: dict, how: str) -> dict:
        """File a document in a known case: the rest of a patient bundle, once its first document found or opened the
        case. The same file already in any case is not added again. Same answer shape as attach."""
        with self.lock, self.db.transaction() as tx:
            tx.lock("intake_cases")
            for c in self._all(tx):
                if any(d["sha256"] == doc["sha256"] and d.get("pages") == doc.get("pages") for d in c["documents"]):
                    return {"case": c, "how": "same file", "duplicate": True, "conflict": False, "new": False}
            c = self.get(cid, tx)
            c["documents"].append({**doc, "at": time.time(), "matched_by": how, "identity": ident})
            for k in ("hospital_id", "abha", "abha_address", "admission", "name_key"):
                c[k] = c.get(k) or ident.get(k)
            c["patient"] = c.get("patient") or ident.get("name")
            self._save(c, tx)
            return {"case": c, "how": how, "duplicate": False, "conflict": False, "new": False}

    def strong_match(self, ident: dict) -> dict | None:
        """The case this identity names by ABHA number or hospital ID, if any: the only matches filed without asking
        when the uploader is asked about the rest (Cases page uploads)."""
        for c in self._all():
            if ident.get("abha") and ident["abha"] == c.get("abha"):
                return c
            if ident.get("abha_address") and ident["abha_address"] == c.get("abha_address"):
                return c
            if ident.get("hospital_id") and hid_key(ident["hospital_id"]) == hid_key(c.get("hospital_id")):
                return c
        return None

    def suggest(self, ident: dict, limit: int = 3, now: float | None = None) -> list[dict]:
        """The cases this document most likely belongs to, best first, each with the reasons, for the uploader to
        choose from. Similar name (a typo, a missing middle name), the same admission date or one inside the stay,
        and how recently the case was added to (a document left out of a zip comes soon after it)."""
        from difflib import SequenceMatcher
        now = now or time.time()
        out = []
        for c in self._all():
            score, why = 0.0, []
            if ident.get("name_key") and c.get("name_key"):
                r = SequenceMatcher(None, ident["name_key"], c["name_key"]).ratio()
                a, b = set(ident["name_key"].split()), set(c["name_key"].split())
                if r >= 0.8 or (a & b and len(a & b) >= min(len(a), len(b))):
                    score += 3 * max(r, 0.8)
                    why.append(f"name '{c.get('patient')}'" + ("" if r > 0.99 else " (similar)"))
            if ident.get("hospital_id") and c.get("hospital_id"):
                k1, k2 = hid_key(ident["hospital_id"]), hid_key(c["hospital_id"])
                if k1[-4:] and k1[-4:] == k2[-4:]:
                    score += 1.5
                    why.append(f"hospital ID ends like {c['hospital_id']}")
            d = _days(ident.get("admission"), c.get("admission"))
            if d is not None and d <= 7:
                score += 2 if d <= 1 else 1
                why.append(f"admitted {c['admission']}")
            last = max([x.get("at") or 0 for x in c["documents"]] + [c.get("created") or 0])
            hours = (now - last) / 3600
            if hours <= 72:
                score += 1.5 if hours <= 2 else 0.75
                why.append("documents added " + ("in the last 2 hours" if hours <= 2 else "in the last 3 days"))
            if score > 0:
                out.append({"case_id": c["id"], "patient": c.get("patient"), "hospital_id": c.get("hospital_id"),
                            "admission": c.get("admission"), "documents": len(c["documents"]), "score": round(score, 2),
                            "why": why})
        out.sort(key=lambda x: -x["score"])
        return out[:limit]

    def open_new(self, doc: dict, ident: dict, how: str) -> dict:
        """A new case for this document, because the uploader said it is a patient with no case yet."""
        with self.lock, self.db.transaction() as tx:
            tx.lock("intake_cases")
            for c in self._all(tx):
                if any(d["sha256"] == doc["sha256"] and d.get("pages") == doc.get("pages") for d in c["documents"]):
                    return {"case": c, "how": "same file", "duplicate": True, "conflict": False, "new": False}
            flags = [] if (ident.get("hospital_id") or ident.get("abha") or ident.get("name_key")) else \
                [f"{doc['filename']}: no patient name or ID found; the uploader opened this case for it."]
            c = {"id": f"case-{uuid.uuid4().hex[:10]}", "created": time.time(), "patient": ident.get("name"),
                 "name_key": ident.get("name_key"), "hospital_id": ident.get("hospital_id"), "abha": ident.get("abha"), "abha_address": ident.get("abha_address"),
                 "admission": ident.get("admission"), "flags": flags,
                 "documents": [{**doc, "at": time.time(), "matched_by": how, "identity": ident}]}
            self._save(c, tx)
            return {"case": c, "how": how, "duplicate": False, "conflict": False, "new": True}

    def move(self, cid: str, sha256: str, to: str) -> dict:
        """A person moves a document to another case (the fix for a wrong or missing match)."""
        with self.lock, self.db.transaction() as tx:      # both cases change together or not at all
            tx.lock("intake_cases")
            src, dst = self.get(cid, tx), self.get(to, tx)
            doc = next((d for d in src["documents"] if d["sha256"] == sha256), None)
            if not doc:
                raise LookupError("that document is not in this case")
            src["documents"] = [d for d in src["documents"] if d is not doc]
            dst["documents"].append({**doc, "matched_by": "moved by a person", "at": time.time()})
            self._save(src, tx)
            self._save(dst, tx)
            return dst
