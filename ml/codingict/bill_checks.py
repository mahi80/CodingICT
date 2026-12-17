"""Arithmetic and consistency checks on a read hospital bill, the ones a TPA desk does by hand:

  quantity x rate   a line that states both ("Pharmacy 10 x 675.00 ... 6,750.00") must multiply out to its amount
  room days         room or ICU days billed must fit the stay (admission to discharge, counted as nights, plus one)
  duplicates        the same description and amount twice is flagged, not removed
  dates             discharge before admission
  amounts           zero or negative charge lines

Each finding names the line, what was expected and what the bill says. Nothing is corrected automatically.
"""
from __future__ import annotations

import datetime as dt
import re
from collections import Counter

_NUM = r"\d[\d,]*(?:\.\d{1,2})?"
_QTY_RATE = re.compile(rf"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:x|×|\*|nos?\.?\s*@|units?\s*@|@)\s*(?:rs\.?\s*|₹\s*|inr\s*)?({_NUM})\b", re.I)
_DAYS = re.compile(r"\(?\b(\d+)\s*(?:days?|nights?)\b\)?", re.I)


def _n(s: str) -> float:
    return float(s.replace(",", ""))


def _d(s: str | None) -> dt.date | None:
    if not s:
        return None
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y", "%d %b %Y", "%d %B %Y"):
        try:
            return dt.datetime.strptime(s.strip(), fmt).date()
        except ValueError:
            continue
    return None


def check(bill: dict) -> list[dict]:
    out: list[dict] = []
    items = bill.get("items") or []
    for it in items:
        desc, amt = it["description"], it["amount"]
        m = _QTY_RATE.search(desc)
        if m:
            q, r = float(m.group(1)), _n(m.group(2))
            if abs(q * r - amt) > 1:
                out.append({"check": "quantity_x_rate", "line": desc, "expected": round(q * r, 2), "billed": amt,
                            "message": f"{desc}: {q:g} x {r:,.2f} = {q * r:,.2f}, but the line says {amt:,.2f}."})
        if amt <= 0:
            out.append({"check": "amount", "line": desc, "billed": amt, "message": f"{desc}: the amount is {amt:,.2f}."})
    a, d = _d(bill.get("admission_date")), _d(bill.get("discharge_date"))
    if a and d and d < a:
        out.append({"check": "dates", "message": f"Discharge ({d}) is before admission ({a})."})
    if a and d and d >= a:
        allowed = (d - a).days + 1
        for it in items:
            if it.get("category") != "room":
                continue
            m = _DAYS.search(it["description"])
            if m and int(m.group(1)) > allowed:
                out.append({"check": "room_days", "line": it["description"], "expected": allowed, "billed": int(m.group(1)),
                            "message": f"{it['description']}: {m.group(1)} days billed, but the stay ({a} to {d}) allows at most {allowed}."})
    dup = Counter((it["description"].lower(), it["amount"]) for it in items)
    for (desc, amt), n in dup.items():
        if n > 1:
            out.append({"check": "duplicate", "line": desc, "billed": amt, "count": n,
                        "message": f"'{desc}' for {amt:,.2f} appears {n} times; check it is not billed twice."})
    return out
