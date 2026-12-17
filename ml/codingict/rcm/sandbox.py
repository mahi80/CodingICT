"""A labelled clearinghouse simulator for demos and tests. It reads a real 837P built here and answers with
standard-shaped 999, 277CA and 835 files for a chosen scenario. It is not a payer and decides nothing: every response
says SANDBOX in its sender ID."""
from __future__ import annotations

import datetime as dt

from .x12 import segments

SCENARIOS = {
    "paid": "Paid: fee-schedule write-off and a co-payment",
    "deductible": "Paid in part: the rest is the patient's deductible",
    "denied_coding": "Denied: diagnosis inconsistent with the procedure (CO-11)",
    "denied_auth": "Denied: authorization absent (CO-197)",
    "denied_necessity": "Denied: not medically necessary (CO-50)",
    "bundled": "Line 2 bundled into line 1 (CO-97)",
    "rejected_999": "File rejected by the clearinghouse (999 R)",
    "rejected_277": "Claim rejected at the payer's front end (277CA A7)",
}


def _env(kind: str, version: str, body: list[str], control: int) -> str:
    now = dt.datetime.now()
    ctrl = f"{control:09d}"
    s = [f"ISA*00*{'':10}*00*{'':10}*ZZ*{'SANDBOX':<15}*ZZ*{'CODINGICT':<15}*{now:%y%m%d}*{now:%H%M}*^*00501*{ctrl}*0*T*:",
         f"GS*{ {'999': 'FA', '277': 'HN', '835': 'HP'}[kind] }*SANDBOX*CODINGICT*{now:%Y%m%d}*{now:%H%M}*{control}*X*{version}",
         f"ST*{kind}*0001*{version}"] + body
    s += [f"SE*{len(body) + 2}*0001", f"GE*1*{control}", f"IEA*1*{ctrl}"]
    return "~\n".join(s) + "~\n"


def _claim(text: str) -> dict:
    out = {"lines": []}
    for s in segments(text):
        if s[0] == "ST":
            out["st"] = s[2]
        elif s[0] == "GS":
            out["gs"] = s[6]
        elif s[0] == "CLM":
            out["pcn"], out["charge"] = s[1], float(s[2])
        elif s[0] == "SV1":
            out["lines"].append({"code": s[1].split(":")[1], "charge": float(s[2])})
    return out


def respond(text: str, scenario: str, control: int, payer_claim_number: str) -> dict:
    if scenario not in SCENARIOS:
        raise ValueError(f"scenario must be one of {', '.join(SCENARIOS)}")
    c = _claim(text)
    ok999 = scenario != "rejected_999"
    ack = _env("999", "005010X231A1", [f"AK1*HC*{c['gs']}*005010X222A1", f"AK2*837*{c['st']}*005010X222A1"]
               + ([] if ok999 else ["IK3*CLM*18**8", "IK4*2*782*6"])
               + [f"IK5*{'A' if ok999 else 'R'}", f"AK9*{'A' if ok999 else 'R'}*1*1*{1 if ok999 else 0}"], control)
    out = {"999": ack}
    if not ok999:
        return out
    cat = "A7:21" if scenario == "rejected_277" else "A1:20"
    out["277CA"] = _env("277", "005010X214", ["BHT*0085*08*1*" + dt.date.today().strftime("%Y%m%d") + "*0000*TH",
                                              f"TRN*2*{c['pcn']}", f"STC*{cat}*{dt.date.today():%Y%m%d}*WQ*{c['charge']:.2f}",
                                              f"REF*1K*{payer_claim_number}"], control + 1)
    if scenario == "rejected_277":
        return out
    charge = c["charge"]
    body, paid, pr, status = [], 0.0, 0.0, "1"
    if scenario == "paid":
        allowed = round(charge * 0.7, 2); pr = 25.0 if allowed > 25 else 0.0; paid = round(allowed - pr, 2)
        cas = [f"CAS*CO*45*{charge - allowed:.2f}"] + ([f"CAS*PR*3*{pr:.2f}"] if pr else [])
    elif scenario == "deductible":
        allowed = round(charge * 0.7, 2); pr = round(min(allowed, 150.0), 2); paid = round(allowed - pr, 2)
        cas = [f"CAS*CO*45*{charge - allowed:.2f}", f"CAS*PR*1*{pr:.2f}"]
    elif scenario in ("denied_coding", "denied_auth", "denied_necessity"):
        code = {"denied_coding": "11", "denied_auth": "197", "denied_necessity": "50"}[scenario]
        status, cas = "4", [f"CAS*CO*{code}*{charge:.2f}"]
    else:  # bundled
        first = c["lines"][0]["charge"]
        allowed = round(first * 0.7, 2); paid = allowed
        cas = []
    body += [f"CLP*{c['pcn']}*{status}*{charge:.2f}*{paid:.2f}*{pr:.2f}*12*{payer_claim_number}*11*1"] + cas
    if scenario == "bundled":
        for i, ln in enumerate(c["lines"]):
            if i == 0:
                body += [f"SVC*HC:{ln['code']}*{ln['charge']:.2f}*{paid:.2f}", f"CAS*CO*45*{ln['charge'] - paid:.2f}"]
            else:
                body += [f"SVC*HC:{ln['code']}*{ln['charge']:.2f}*0.00", f"CAS*CO*97*{ln['charge']:.2f}"]
    head = [f"BPR*I*{paid:.2f}*C*ACH*CCP*01*999999999*DA*123456*1234567890**01*999988880*DA*98765*{dt.date.today():%Y%m%d}",
            f"TRN*1*SBX{control:07d}*1234567890", "N1*PR*SANDBOX PAYER", "N1*PE*PROVIDER"]
    out["835"] = _env("835", "005010X221A1", head + body, control + 2)
    return out
