"""Turn extracted terms into plain-language findings, red flags and a policy the shared calculator can run."""
from __future__ import annotations


def inr(v: float | None) -> str:
    if v is None:
        return "-"
    v = round(float(v))
    s = str(abs(v))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:]); head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts) + "," + tail
    return ("-" if v < 0 else "") + "₹" + s


def room_cap(terms: dict, si: float | None) -> float | None:
    r = (terms.get("room_rent") or {}).get("value")
    if not r or r["kind"] == "none":
        return None
    if r["kind"] == "amount":
        return r["per_day"]
    return si * r["pct"] / 100 if si else None


def flags(terms: dict, age: int | None = None, sum_insured: float | None = None) -> list[dict]:
    si = sum_insured or (terms.get("sum_insured") or {}).get("value")
    out: list[dict] = []

    def add(level, title, meaning, key=None, ask=None):
        t = terms.get(key) if key else None
        out.append({"level": level, "title": title, "meaning": meaning, "ask": ask,
                    "page": t.get("page") if isinstance(t, dict) else None, "quote": t.get("quote") if isinstance(t, dict) else None})

    cap = room_cap(terms, si)
    prop = bool(terms.get("proportionate_deduction"))
    if cap:
        example = cap * 1.6
        add("high", f"Room rent is capped at {inr(cap)} a day",
            f"If you take a room costing {inr(example)} a day, the room is paid only up to {inr(cap)}"
            + (", and because this policy uses proportionate deduction, doctor, surgery and test charges are also cut to "
               f"{cap / example:.0%} of the bill. Medicines and implants are usually not cut. Pick a room within the cap." if prop else
               ". Pick a room within the cap or pay the difference."), "room_rent",
            "Which room categories at my hospital fall within the cap?")
    elif (terms.get("room_rent") or {}).get("value", {}).get("kind") == "none":
        add("good", "No room rent cap found", "The wording allows any room (or up to the sum insured), so no proportionate deduction from room choice.", "room_rent")
    else:
        add("ask", "Room rent limit not found", "Room rent caps cause the biggest surprise deductions. The wording we read does not state one clearly.",
            None, "Is there a room rent limit or room category limit, and does proportionate deduction apply?")
    for key in ("copay", "copay_age", "copay_zone", "copay_nonnetwork"):
        c = (terms.get(key) or {}).get("value")
        if not c:
            continue
        who = {"copay": "on every claim", "copay_age": f"once the insured is {c['age_from']} or older" if c.get("age_from") else "above an age",
               "copay_zone": "if you are treated in a costlier city or zone than the one you pay premium for",
               "copay_nonnetwork": "at hospitals outside the insurer's network"}[key]
        applies = key != "copay_age" or age is None or (c.get("age_from") and age >= c["age_from"])
        add("high" if applies else "medium", f"You pay {c['pct']:g}% of every bill {who}",
            f"On a {inr(300000)} hospital bill that is {inr(300000 * c['pct'] / 100)} from your pocket, on top of anything not covered.", key)
    ped = (terms.get("ped_wait_months") or {}).get("value")
    if ped:
        add("high" if ped > 24 else "medium", f"Pre-existing diseases are covered only after {ped} months",
            "Any illness you had or were treated for before buying (for example diabetes, blood pressure, thyroid, joint pain) is not paid "
            f"for until {ped} months of continuous cover. Declare every such condition when you buy: an undeclared one can lead to a full "
            "claim rejection." + (" This is longer than the 36-month maximum IRDAI set from April 2024; check the date of the wording."
                                  if ped > 36 else ""), "ped_wait_months")
    else:
        add("ask", "Pre-existing disease waiting period not found", "This decides when conditions you already have get covered.",
            None, "What is the waiting period for pre-existing diseases, and is it reduced if I port from my current policy?")
    sw = (terms.get("specific_wait_months") or {}).get("value")
    if sw:
        add("medium", f"Listed illnesses and surgeries wait {sw} months",
            "Common planned surgeries (cataract, hernia, knee replacement, piles, stones and others in the list) are not paid in the "
            f"first {sw} months, even if the problem starts after you buy.", "specific_wait_months")
    iw = (terms.get("initial_wait_days") or {}).get("value")
    if iw:
        add("info", f"First {iw} days: accidents only", f"Illnesses that start in the first {iw} days are not covered.", "initial_wait_days")
    for name, s in (terms.get("sub_limits") or {}).items():
        lim = s["amount"] if s.get("amount") else (si * s["pct"] / 100 if si and s.get("pct") else None)
        out.append({"level": "high", "title": f"{name.capitalize()} is limited to {inr(lim) if lim else str(s.get('pct')) + '% of the sum insured'}",
                    "meaning": "Whatever your sum insured, this treatment is paid only up to this amount; the rest is yours.",
                    "ask": None, "page": s["page"], "quote": s["quote"]})
    cons = (terms.get("consumables") or {}).get("value")
    if cons and not cons["covered"]:
        add("medium", "Consumables are not paid", "Gloves, masks, syringes, kits and similar items on the bill are excluded. Ask whether a "
            "consumables add-on is available.", "consumables")
    elif cons and cons["covered"]:
        add("good", "Consumables are covered", "Non-medical items on the bill are paid (check whether it needs an add-on).", "consumables")
    if terms.get("restoration"):
        add("good", "Sum insured is restored after a claim", "If you use up the cover, it is refilled for later claims in the same year (check whether the same illness qualifies).", "restoration")
    for key, label in (("pre_hosp_days", "before"), ("post_hosp_days", "after")):
        d = (terms.get(key) or {}).get("value")
        if d:
            add("info", f"Costs {d} days {label} admission are covered", "Keep every bill and prescription from this period; they are claimed by reimbursement.", key)
    if terms.get("maternity_excluded"):
        add("medium", "Maternity looks excluded", "Delivery and pregnancy costs appear not to be covered.", "maternity_excluded")
    elif (terms.get("maternity_wait_months") or {}).get("value"):
        m = terms["maternity_wait_months"]["value"]
        add("medium", f"Maternity waits {m} months", f"Delivery is paid only after {m} months of cover.", "maternity_wait_months")
    order = {"high": 0, "medium": 1, "ask": 2, "info": 3, "good": 4}
    return sorted(out, key=lambda f: order[f["level"]])


def to_policy(terms: dict, sum_insured: float | None = None, age: int | None = None, zone_copay: bool = False,
              non_network: bool = False) -> dict:
    si = sum_insured or (terms.get("sum_insured") or {}).get("value")
    if not si:
        raise ValueError("enter the sum insured: it was not found in the wording")
    p: dict = {"source": "policy wording (as read)", "version": "advisor", "sum_insured": float(si), "used_sum_insured": 0,
               "copay_pct": 0, "tax_payable": True, "non_payable": [], "sub_limits": {}, "disease_sublimits": [],
               "proportionate_deduction": bool(terms.get("proportionate_deduction")),
               "proportionate_categories": ["surgery", "consultation", "investigation", "other"]}
    cap = room_cap(terms, si)
    if cap:
        p["room_rent_cap_per_day"] = cap
    pct = 0.0
    for key in ("copay", "copay_age", "copay_zone", "copay_nonnetwork"):
        c = (terms.get(key) or {}).get("value")
        if not c:
            continue
        if key == "copay" or (key == "copay_age" and age is not None and c.get("age_from") and age >= c["age_from"]) \
                or (key == "copay_zone" and zone_copay) or (key == "copay_nonnetwork" and non_network):
            pct += c["pct"]
    p["copay_pct"] = min(pct, 100)
    cons = (terms.get("consumables") or {}).get("value")
    if cons and not cons["covered"]:
        p["non_payable"].append({"match": "consumable|disposable|kit|gloves", "clause": "consumables exclusion"})
    for name, s in (terms.get("sub_limits") or {}).items():
        lim = s["amount"] if s.get("amount") else (si * s["pct"] / 100 if s.get("pct") else None)
        if lim:
            p["disease_sublimits"].append({"match": s["match"], "limit": lim, "clause": f"sub-limit: {name} (page {s['page']})"})
    waits = []
    if (terms.get("specific_wait_months") or {}).get("value"):
        from .extract import PROCEDURES
        waits.append({"name": f"listed illnesses, {terms['specific_wait_months']['value']} months",
                      "match": "|".join(v for k, v in PROCEDURES.items() if "modern" not in k and "dialysis" not in k),
                      "months": terms["specific_wait_months"]["value"], "clause": f"page {terms['specific_wait_months']['page']}"})
    if (terms.get("initial_wait_days") or {}).get("value"):
        waits.append({"name": f"first {terms['initial_wait_days']['value']} days", "match": "(?!accident).",
                      "days": terms["initial_wait_days"]["value"], "clause": f"page {terms['initial_wait_days']['page']}"})
    p["waiting_periods"] = waits
    if (terms.get("ped_wait_months") or {}).get("value"):
        p["pre_existing"] = {"waiting_months": terms["ped_wait_months"]["value"], "conditions": [],
                             "clause": f"page {terms['ped_wait_months']['page']}"}
    return p
