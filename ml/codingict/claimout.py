"""Hand a finished claim to billing systems: FHIR R4 and an X12 837P fragment.

We only emit what the coding step knows: diagnosis codes and the E/M service. Identities, payer ids, dates and
charges live in the billing system; they are listed in `missing` rather than invented.
"""
from __future__ import annotations

ICD10CM_SYSTEM = "http://hl7.org/fhir/sid/icd-10-cm"
CPT_SYSTEM = "http://www.ama-assn.org/go/cpt"
MAX_HI = 12  # an 837P HI segment group holds up to 12 diagnoses


def _claim_parts(claim: dict) -> tuple[str, list[dict], dict | None]:
    if not claim or not claim.get("icd10"):
        raise ValueError("Only a finalized claim with at least one diagnosis can be exported.")
    return claim["encounter_id"], claim["icd10"], claim.get("em")


def to_fhir(claim: dict) -> dict:
    eid, dx, em = _claim_parts(claim)
    entries, refs = [], []
    enc = {"resourceType": "Encounter", "id": f"enc-{eid}", "status": "finished",
           "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "AMB"}}
    entries.append({"fullUrl": f"urn:uuid:enc-{eid}", "resource": enc})
    for i, d in enumerate(dx, 1):
        cid = f"cond-{eid}-{i}"
        entries.append({"fullUrl": f"urn:uuid:{cid}", "resource": {
            "resourceType": "Condition", "id": cid,
            "clinicalStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": "active"}]},
            "code": {"coding": [{"system": ICD10CM_SYSTEM, "code": d["code"], "display": d.get("title", "")}]},
            "encounter": {"reference": f"Encounter/enc-{eid}"}}})
        refs.append(cid)
    cl = {"resourceType": "Claim", "id": f"claim-{eid}", "status": "draft",
          "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/claim-type", "code": "professional"}]},
          "use": "claim", "priority": {"coding": [{"code": "normal"}]},
          "diagnosis": [{"sequence": i, "diagnosisCodeableConcept": {"coding": [{"system": ICD10CM_SYSTEM, "code": d["code"]}]},
                         "type": [{"coding": [{"code": "principal" if i == 1 else "secondary"}]}]} for i, d in enumerate(dx, 1)],
          "item": [], "supportingInfo": [{"sequence": 1, "category": {"coding": [{"code": "info"}]},
                                          "valueString": f"Coded by CodingICT, source: {claim.get('source', 'unknown')}"}]}
    if em:
        cl["item"].append({"sequence": 1, "diagnosisSequence": list(range(1, len(dx) + 1)),
                           "productOrService": {"coding": [{"system": CPT_SYSTEM, "code": em["code"], "display": em.get("title", "")}]}})
    entries.append({"fullUrl": f"urn:uuid:claim-{eid}", "resource": cl})
    return {"resourceType": "Bundle", "type": "collection", "id": f"bundle-{eid}", "entry": entries,
            "meta": {"tag": [{"code": "draft", "display": "Needs patient, provider, insurance and charges from the billing system"}]},
            "missing": ["Claim.patient", "Claim.provider", "Claim.insurer", "Claim.insurance", "Claim.created", "item.unitPrice"]}


def to_x12_837p(claim: dict) -> dict:
    """Only the clinical segments of a professional claim: HI (diagnoses) and SV1 (E/M line). Not a complete 837P."""
    eid, dx, em = _claim_parts(claim)
    hi = []
    for i, d in enumerate(dx[:MAX_HI]):
        hi.append(f"{'ABK' if i == 0 else 'ABF'}:{d['code'].replace('.', '')}")
    segs = ["HI*" + "*".join(hi) + "~"]
    if em:
        pointers = ":".join(str(i + 1) for i in range(min(len(dx), 4)))
        segs.append(f"SV1*HC:{em['code']}*{{charge}}*UN*1***{pointers}~")
    notes = []
    if len(dx) > MAX_HI:
        notes.append(f"{len(dx) - MAX_HI} diagnosis code(s) beyond the 12 an 837P holds were left out.")
    return {"encounter_id": eid, "segments": segs, "notes": notes,
            "missing": ["ISA/GS envelope", "BHT", "Billing provider NPI and tax id (2010AA)", "Subscriber and payer (2000B/2010BB)",
                        "CLM total charge and place of service", "SV1 charge amount ({charge})", "DTP service date (472)"]}
