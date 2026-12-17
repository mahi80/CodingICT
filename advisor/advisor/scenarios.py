"""Illustrative admissions run through the policy: what the insurer pays and what you pay, line by line.

The bills are invented round figures for illustration, not any hospital's tariff. Real bills vary a lot by city,
hospital and room; the point is to show which policy terms bite, and by how much.
"""
from __future__ import annotations

import copy
import re
import datetime as dt

from . import report

ROOMS = {"ward": ("General ward", 2000), "twin": ("Twin sharing", 4500), "single": ("Single private room", 7500),
         "deluxe": ("Deluxe room", 12000)}
CITY = {"metro": 1.0, "tier2": 0.7}

# lines: (description, category, metro amount); "{room}" lines are filled from the room choice
SCENARIOS = {
    "dengue": {"name": "Dengue, 4 days in hospital", "diagnosis": "dengue fever with low platelets", "days": 4, "lines": [
        ("Consultation and doctor visits", "consultation", 8000), ("Pharmacy and medicines", "pharmacy", 18000),
        ("Laboratory tests and platelet counts", "investigation", 14000), ("Consumables and disposables", "consumables", 6000)]},
    "appendix": {"name": "Appendix removal (keyhole), 3 days", "diagnosis": "acute appendicitis, laparoscopic appendectomy", "days": 3, "lines": [
        ("Surgeon and anaesthetist fees", "surgery", 45000), ("Operation theatre charges", "surgery", 25000),
        ("Pharmacy and medicines", "pharmacy", 15000), ("Laboratory and scan", "investigation", 9000),
        ("Consultation and doctor visits", "consultation", 6000), ("Consumables and surgical disposables", "consumables", 12000)]},
    "knee": {"name": "Knee replacement, one knee, 5 days", "diagnosis": "osteoarthritis knee, total knee replacement", "days": 5, "lines": [
        ("Surgeon and anaesthetist fees for knee replacement", "surgery", 90000), ("Operation theatre charges", "surgery", 40000),
        ("Knee implant", "implant", 90000), ("Pharmacy and medicines", "pharmacy", 25000),
        ("Physiotherapy and doctor visits", "consultation", 12000), ("X-ray and laboratory tests", "investigation", 10000),
        ("Consumables and surgical disposables", "consumables", 18000)]},
    "cataract": {"name": "Cataract surgery, one eye, day care", "diagnosis": "cataract, phacoemulsification with lens", "days": 1, "lines": [
        ("Cataract surgery package with surgeon fees", "surgery", 35000), ("Intraocular lens", "implant", 25000),
        ("Pharmacy and eye drops", "pharmacy", 3000), ("Consumables", "consumables", 2000)]},
    "delivery": {"name": "Normal delivery, 2 days", "diagnosis": "normal delivery, maternity", "days": 2, "lines": [
        ("Obstetrician and labour room charges", "surgery", 30000), ("Paediatrician visit", "consultation", 4000),
        ("Pharmacy and medicines", "pharmacy", 7000), ("Laboratory tests", "investigation", 4000), ("Consumables", "consumables", 3000)]},
    "angioplasty": {"name": "Angioplasty with one stent, 3 days", "diagnosis": "coronary artery disease, angioplasty with stent", "days": 3, "lines": [
        ("Cardiologist and procedure fees for angioplasty", "surgery", 90000), ("Cath lab charges", "surgery", 45000),
        ("Coronary stent", "implant", 30000), ("Pharmacy and medicines", "pharmacy", 25000),
        ("ECG, echo and laboratory tests", "investigation", 15000), ("Consumables and disposables", "consumables", 15000)]},
}


def bill_for(sid: str, room: str, city: str) -> dict:
    sc = SCENARIOS[sid]
    k = CITY[city]
    rname, rate = ROOMS[room]
    items = [{"description": f"Room rent, {rname.lower()} ({sc['days']} days)", "category": "room",
              "amount": round(rate * k * sc["days"])}]
    items += [{"description": d, "category": c, "amount": round(a * k)} for d, c, a in sc["lines"]]
    return {"items": items, "tax": 0, "bill_total": sum(i["amount"] for i in items), "illustrative": True}


def run(terms: dict, sid: str, *, room: str = "single", city: str = "metro", sum_insured: float | None = None,
        age: int | None = None, months_held: int = 12, existing_condition: bool = False, zone_copay: bool = False,
        non_network: bool = False) -> dict:
    from codingict.policies.rules_extra import apply_rules
    from codingict.tpa.eligibility import check

    if sid not in SCENARIOS or room not in ROOMS or city not in CITY:
        raise ValueError("unknown scenario, room or city")
    sc = SCENARIOS[sid]
    policy = report.to_policy(terms, sum_insured, age, zone_copay, non_network)
    bill = bill_for(sid, room, city)
    today = dt.date.today()
    start = today - dt.timedelta(days=int(months_held * 30.4))
    elig_policy = copy.deepcopy(policy)
    if existing_condition and elig_policy.get("pre_existing"):
        elig_policy["pre_existing"]["conditions"] = [sc["diagnosis"]]
    elig = check(elig_policy, sc["diagnosis"], start.isoformat(), today.isoformat())
    billed = bill["bill_total"]
    if elig["blocking"]:
        why = [f["detail"] + f" ({f['clause']})" for f in elig["findings"] if f["status"] == "not_served"]
        return {"scenario": sc["name"], "room": ROOMS[room][0], "city": city, "billed": billed, "insurer_pays": 0, "you_pay": billed,
                "not_covered": True, "reasons": why, "lines": [], "steps": [], "eligibility": elig, "bill": bill}
    calc_policy = {k: v for k, v in policy.items() if k not in ("waiting_periods", "pre_existing", "disease_sublimits")}
    calc_bill = copy.deepcopy(bill)
    for it in calc_bill["items"]:
        if it["category"] == "implant":
            it["category"] = "other_implant"   # implants are not cut by proportionate deduction
    out = apply_rules(calc_bill, calc_policy, room_days=sc["days"])
    t = out["totals"]
    reasons = []
    for l in out["lines"]:
        cut = l["billed"] - l["allowed"]
        if cut > 0.5:
            reasons.append({"line": l["description"], "billed": l["billed"], "paid": round(l["allowed"]), "cut": round(cut),
                            "why": "; ".join(l["reasons"]) or "sub-limit"})
    payable = t["payable"]
    for sub in policy.get("disease_sublimits", []):
        if re.search(sub["match"], sc["diagnosis"], re.I) and payable > sub["limit"]:
            reasons.append({"line": "Treatment limit for the whole claim", "billed": None, "paid": None,
                            "cut": round(payable - sub["limit"]), "why": sub["clause"]})
            payable = sub["limit"]
    if t["copay"]:
        reasons.append({"line": "Co-pay on the whole claim", "billed": None, "paid": None, "cut": round(t["copay"]),
                        "why": f"{policy['copay_pct']:g}% co-pay"})
    return {"scenario": sc["name"], "room": ROOMS[room][0], "city": city, "billed": billed, "insurer_pays": round(payable),
            "you_pay": round(billed - payable), "not_covered": False, "reasons": reasons, "steps": out["steps"],
            "warnings": out.get("warnings", []), "eligibility": elig, "bill": bill}
