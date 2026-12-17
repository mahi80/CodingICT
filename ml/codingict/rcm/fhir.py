"""FHIR R4 write-back of a finished US claim: a transaction Bundle with Patient, Organization (billing provider),
Coverage and Claim, so the codes and charges land in the EHR's billing module instead of bypassing it.

Built only from the claim's own data. `check()` lists what an EHR will need that the claim lacks; the receiving EHR's
own profile validation still decides acceptance.
"""
from __future__ import annotations

ICD10CM = "http://hl7.org/fhir/sid/icd-10-cm"
CPT = "http://www.ama-assn.org/go/cpt"
NPI = "http://hl7.org/fhir/sid/us-npi"


def check(c: dict) -> list[str]:
    missing = []
    for k in ("billing_provider", "subscriber", "payer", "service_date", "diagnoses", "lines"):
        if not c.get(k):
            missing.append(k.replace("_", " "))
    return missing


def bundle(c: dict) -> dict:
    missing = check(c)
    if missing:
        raise ValueError("the claim lacks: " + ", ".join(missing))
    pid, oid, cov, cid = f"pat-{c['id']}", f"org-{c['id']}", f"cov-{c['id']}", f"claim-{c['id']}"
    sub, bp, payer = c["subscriber"], c["billing_provider"], c["payer"]
    patient = {"resourceType": "Patient", "identifier": [{"system": "urn:member-id", "value": sub["member_id"]}],
               "name": [{"family": sub["last"], "given": [sub["first"]]}], "birthDate": sub["dob"],
               "gender": {"M": "male", "F": "female"}.get(str(sub.get("sex")).upper(), "unknown"),
               "address": [{"line": [sub["address"]["line"]], "city": sub["address"]["city"], "state": sub["address"]["state"],
                            "postalCode": sub["address"]["zip"]}]}
    org = {"resourceType": "Organization", "identifier": [{"system": NPI, "value": bp["npi"]}], "name": bp["name"]}
    insurer = {"resourceType": "Organization", "identifier": [{"system": "urn:payer-id", "value": payer["payer_id"]}], "name": payer["name"]}
    coverage = {"resourceType": "Coverage", "status": "active", "subscriberId": sub["member_id"],
                "beneficiary": {"reference": f"urn:uuid:{pid}"}, "payor": [{"reference": f"urn:uuid:ins-{c['id']}"}]}
    claim = {"resourceType": "Claim", "status": "active",
             "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/claim-type", "code": "professional"}]},
             "use": "claim", "patient": {"reference": f"urn:uuid:{pid}"}, "created": c["service_date"],
             "provider": {"reference": f"urn:uuid:{oid}"}, "insurer": {"reference": f"urn:uuid:ins-{c['id']}"},
             "priority": {"coding": [{"code": "normal"}]},
             "identifier": [{"system": "urn:patient-control-number", "value": c["patient_control_number"]}],
             "insurance": [{"sequence": 1, "focal": True, "coverage": {"reference": f"urn:uuid:{cov}"}}],
             "diagnosis": [{"sequence": i, "diagnosisCodeableConcept": {"coding": [{"system": ICD10CM, "code": d}]}}
                           for i, d in enumerate(c["diagnoses"], 1)],
             "item": [{"sequence": i, "diagnosisSequence": ln.get("pointers") or [1],
                       "productOrService": {"coding": [{"system": CPT, "code": ln["code"]}]},
                       "modifier": [{"coding": [{"code": m}]} for m in ln.get("modifiers") or []] or None,
                       "servicedDate": ln.get("service_date") or c["service_date"],
                       "locationCodeableConcept": {"coding": [{"system": "https://www.cms.gov/Medicare/Coding/place-of-service-codes",
                                                               "code": c.get("place_of_service", "11")}]},
                       "quantity": {"value": ln.get("units", 1)}, "unitPrice": {"value": float(ln["charge"]) / float(ln.get("units", 1) or 1), "currency": "USD"},
                       "net": {"value": float(ln["charge"]), "currency": "USD"}} for i, ln in enumerate(c["lines"], 1)],
             "total": {"value": float(c["total_charge"]), "currency": "USD"}}
    for it in claim["item"]:
        if it["modifier"] is None:
            del it["modifier"]
    entries = []
    for uid, res in ((pid, patient), (oid, org), (f"ins-{c['id']}", insurer), (cov, coverage), (cid, claim)):
        entries.append({"fullUrl": f"urn:uuid:{uid}", "resource": res, "request": {"method": "POST", "url": res["resourceType"]}})
    return {"resourceType": "Bundle", "type": "transaction", "entry": entries}
