"""Eligibility (270 out, 271 back) and claim status (276 out, 277 back), with a labelled sandbox for both.

The 271 reader picks out what a biller needs before a visit: is coverage active, plan name, deductible, co-pay and
co-insurance for the service type asked about. The 277 reader returns the status category: A acknowledged,
P pending, F finalized, R / E errors. Neither decides anything: an inactive or unknown answer goes to a person.
"""
from __future__ import annotations

import datetime as dt

from .x12 import _clean, _date, segments

STATUS_CATEGORY = {"A": "acknowledged", "P": "pending", "F": "finalized", "R": "request error", "E": "response error",
                   "D": "data search unsuccessful"}


def _env(kind: str, version: str, body: list[str], control: int, sender="CODINGICT", receiver="CLEARINGHOUSE") -> str:
    now = dt.datetime.now()
    ctrl = f"{control:09d}"
    gs = {"270": "HS", "271": "HB", "276": "HR", "277": "HN"}[kind]
    s = [f"ISA*00*{'':10}*00*{'':10}*ZZ*{sender:<15}*ZZ*{receiver:<15}*{now:%y%m%d}*{now:%H%M}*^*00501*{ctrl}*0*T*:",
         f"GS*{gs}*{sender}*{receiver}*{now:%Y%m%d}*{now:%H%M}*{control}*X*{version}", f"ST*{kind}*0001*{version}"] + body
    s += [f"SE*{len(body) + 2}*0001", f"GE*1*{control}", f"IEA*1*{ctrl}"]
    return "~\n".join(s) + "~\n"


def build_270(provider: dict, subscriber: dict, payer: dict, control: int, service_type: str = "30",
              on: str | None = None) -> str:
    on = on or dt.date.today().isoformat()
    body = ["BHT*0022*13*" + f"EL{control:08d}" + f"*{dt.date.today():%Y%m%d}*{dt.datetime.now():%H%M}",
            "HL*1**20*1", f"NM1*PR*2*{_clean(payer['name'])}*****PI*{_clean(payer['payer_id'])}",
            "HL*2*1*21*1", f"NM1*1P*2*{_clean(provider['name'])}*****XX*{provider['npi']}",
            "HL*3*2*22*0", f"TRN*1*EL{control:08d}*9CODINGICT",
            f"NM1*IL*1*{_clean(subscriber['last'])}*{_clean(subscriber['first'])}****MI*{_clean(subscriber['member_id'])}",
            f"DMG*D8*{_date(subscriber['dob'])}", f"DTP*291*D8*{_date(on)}", f"EQ*{service_type}"]
    return _env("270", "005010X279A1", body, control)


def parse_271(text: str) -> dict:
    out = {"active": None, "plan": None, "benefits": [], "errors": [], "trace": None}
    for s in segments(text):
        if s[0] == "TRN" and len(s) > 2:
            out["trace"] = s[2]
        elif s[0] == "AAA":
            out["errors"].append({"code": s[3] if len(s) > 3 else None, "follow_up": s[4] if len(s) > 4 else None})
        elif s[0] == "EB":
            code = s[1]
            if code in ("1", "2", "3", "4", "5"):
                out["active"] = True if out["active"] is not False else out["active"]
                if len(s) > 5 and s[5]:
                    out["plan"] = s[5]
            elif code == "6":
                out["active"] = False
            b = {"code": code, "kind": {"1": "active coverage", "6": "inactive", "C": "deductible", "B": "co-payment",
                                        "A": "co-insurance", "G": "out-of-pocket limit"}.get(code, code),
                 "service_type": s[3] if len(s) > 3 else None, "period": s[6] if len(s) > 6 else None,
                 "amount": float(s[7]) if len(s) > 7 and s[7] else None, "percent": float(s[8]) if len(s) > 8 and s[8] else None,
                 "network": s[12] if len(s) > 12 else None}
            out["benefits"].append(b)
    out["status"] = "active" if out["active"] else "inactive" if out["active"] is False else "unknown"
    return out


def build_276(claim: dict, control: int) -> str:
    sub, bp, payer = claim["subscriber"], claim["billing_provider"], claim["payer"]
    body = [f"BHT*0010*13*CS{control:08d}*{dt.date.today():%Y%m%d}*{dt.datetime.now():%H%M}",
            "HL*1**20*1", f"NM1*PR*2*{_clean(payer['name'])}*****PI*{_clean(payer['payer_id'])}",
            "HL*2*1*21*1", f"NM1*41*2*{_clean(bp['name'])}*****46*CODINGICT",
            "HL*3*2*19*1", f"NM1*1P*2*{_clean(bp['name'])}*****XX*{bp['npi']}",
            "HL*4*3*22*0", f"NM1*IL*1*{_clean(sub['last'])}*{_clean(sub['first'])}****MI*{_clean(sub['member_id'])}",
            f"TRN*1*{_clean(claim['patient_control_number'])}",
            f"REF*1K*{_clean(claim.get('payer_claim_number') or '')}" if claim.get("payer_claim_number") else None,
            f"AMT*T3*{float(claim['total_charge']):.2f}", f"DTP*472*D8*{_date(claim['service_date'])}"]
    return _env("276", "005010X212", [b for b in body if b], control)


def parse_277(text: str) -> dict:
    claims, cur = [], None
    for s in segments(text):
        if s[0] == "TRN" and len(s) > 2 and s[1] == "2":
            cur = {"pcn": s[2], "statuses": []}
            claims.append(cur)
        elif s[0] == "STC" and cur is not None:
            cat = s[1].split(":")
            cur["statuses"].append({"category": cat[0], "status": cat[1] if len(cat) > 1 else None,
                                    "group": STATUS_CATEGORY.get(cat[0][:1], cat[0]), "date": s[2] if len(s) > 2 else None,
                                    "amount": float(s[4]) if len(s) > 4 and s[4] else None,
                                    "paid": float(s[5]) if len(s) > 5 and s[5] else None})
    return {"type": "277", "claims": claims}


# -------------------------------------------------------------------- sandbox answers
ELIGIBILITY_SCENARIOS = {"active": "Active coverage with deductible, co-pay and co-insurance",
                         "inactive": "Coverage inactive on that date", "not_found": "Member not found"}
STATUS_SCENARIOS = {"pending": "Pending: in process (P1)", "paid": "Finalized: paid (F1)", "denied": "Finalized: denied (F2)",
                    "not_found": "Claim not found (D0)"}


def sandbox_271(text_270: str, scenario: str, control: int) -> str:
    if scenario not in ELIGIBILITY_SCENARIOS:
        raise ValueError(f"scenario must be one of {', '.join(ELIGIBILITY_SCENARIOS)}")
    seg = segments(text_270)
    trn = next((g[2] for g in seg if g[0] == "TRN"), "")
    il = next(g for g in seg if g[0] == "NM1" and g[1] == "IL")
    st = next((g[1] for g in seg if g[0] == "EQ"), "30")
    body = ["BHT*0022*11*" + trn + f"*{dt.date.today():%Y%m%d}*0000", "HL*1**20*1", "NM1*PR*2*SANDBOX PAYER*****PI*SBX01",
            "HL*2*1*21*1", "NM1*1P*2*PROVIDER*****XX*1234567893", "HL*3*2*22*0", f"TRN*2*{trn}*9SANDBOX", "*".join(il)]
    if scenario == "not_found":
        body.append("AAA*Y**75*C")
    elif scenario == "inactive":
        body.append(f"EB*6**{st}")
    else:
        body += [f"EB*1**{st}**SANDBOX PPO GOLD", f"EB*C*IND*{st}***23*1500.00*****Y", f"EB*C*IND*{st}***29*640.00*****Y",
                 f"EB*B*IND*{st}***27*25.00*****Y", f"EB*A*IND*{st}****0.20****Y", f"EB*G*IND*{st}***23*6000.00*****Y"]
    return _env("271", "005010X279A1", body, control, "SANDBOX", "CODINGICT")


def sandbox_277(text_276: str, scenario: str, control: int) -> str:
    if scenario not in STATUS_SCENARIOS:
        raise ValueError(f"scenario must be one of {', '.join(STATUS_SCENARIOS)}")
    seg = segments(text_276)
    pcn = next((g[2] for g in seg if g[0] == "TRN"), "")
    amt = next((g[2] for g in seg if g[0] == "AMT"), "0")
    code = {"pending": "P1:20", "paid": "F1:65", "denied": "F2:88", "not_found": "D0:35"}[scenario]
    paid = f"*{float(amt) * 0.7:.2f}" if scenario == "paid" else ""
    body = [f"BHT*0010*08*{pcn}*{dt.date.today():%Y%m%d}*0000*DG", "HL*1**20*1", "NM1*PR*2*SANDBOX PAYER*****PI*SBX01",
            f"TRN*2*{pcn}", f"STC*{code}*{dt.date.today():%Y%m%d}**{float(amt):.2f}{paid}"]
    return _env("277", "005010X212", body, control, "SANDBOX", "CODINGICT")
