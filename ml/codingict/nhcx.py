"""A cashless claim as an NHCX claim bundle (FHIR R4), and a structural check of it. Nothing is sent: NHCX needs
participant registration with the National Health Authority through a partner, so this builds and checks the
bundle a hospital or TPA would exchange, ready for the day a connection exists.

Profiles: the NRCeS "FHIR Implementation Guide for ABDM", release 6.5.0 (nrces.in/ndhm/fhir/r4). The ClaimBundle
is a Bundle of type "collection" with at least one Claim; the Claim profile requires identifier, status, type, use,
patient, created, insurer, provider, priority, at least one insurance (sequence, focal, coverage), at least one
item (sequence, productOrService) and at least one diagnosis (sequence, diagnosis, type). The check below enforces
those and that every reference resolves inside the bundle. It is not the official validator: before going live, run
the bundle through the NRCeS / NHCX validator with the published package (HAPI FHIR), as the guide describes.
"""
from __future__ import annotations

import datetime as dt
import re
import uuid

IG = "https://nrces.in/ndhm/fhir/r4/StructureDefinition"
PROFILE = {"bundle": f"{IG}/ClaimBundle", "claim": f"{IG}/Claim", "patient": f"{IG}/Patient",
           "organization": f"{IG}/Organization", "coverage": f"{IG}/Coverage"}
ICD10 = "http://hl7.org/fhir/sid/icd-10"
_ICD = re.compile(r"\b([A-TV-Z][0-9]{2}(?:\.[0-9A-Z]{1,4})?)\b")
USES = ("preauthorization", "claim", "predetermination")


def _iso(ts: float | None) -> str:
    return dt.datetime.fromtimestamp(ts or 0, dt.timezone.utc).isoformat(timespec="seconds")


def _ref(entry: dict) -> dict:
    return {"reference": entry["fullUrl"]}


def _entry(resource: dict) -> dict:
    return {"fullUrl": f"urn:uuid:{uuid.uuid4()}", "resource": resource}


def _money(v: float | None) -> dict:
    return {"value": round(float(v or 0), 2), "currency": "INR"}


def claim_bundle(c: dict, use: str | None = None, now: float | None = None) -> dict:
    """The claim `c` (tpa/claims.py) as a ClaimBundle. `use`: preauthorization before discharge, claim after."""
    use = use or ("claim" if c.get("final_bill") or c.get("route") == "reimbursement" else "preauthorization")
    if use not in USES:
        raise ValueError(f"use must be one of {', '.join(USES)}")
    policy = c.get("policy") or {}
    patient = _entry({"resourceType": "Patient", "meta": {"profile": [PROFILE["patient"]]},
                      "identifier": [{"system": "urn:codingict:member-id", "value": str(c.get("member_id") or c["patient"])}],
                      "name": [{"text": c["patient"]}]})
    insurer = _entry({"resourceType": "Organization", "meta": {"profile": [PROFILE["organization"]]},
                      "name": policy.get("insurer") or policy.get("name") or "Insurer (not named in the policy record)"})
    provider = _entry({"resourceType": "Organization", "meta": {"profile": [PROFILE["organization"]]}, "name": c["hospital"]})
    coverage = _entry({"resourceType": "Coverage", "meta": {"profile": [PROFILE["coverage"]]}, "status": "active",
                       "identifier": [{"system": "urn:codingict:policy", "value": str(c.get("policy_id") or "unknown")}],
                       "subscriberId": str(c.get("member_id") or ""), "beneficiary": _ref(patient), "payor": [_ref(insurer)]})
    if not coverage["resource"]["subscriberId"]:
        del coverage["resource"]["subscriberId"]

    bill = c.get("final_bill") or {}
    if use == "claim" and bill.get("items"):
        items = [{"sequence": i, "productOrService": {"text": it.get("description") or "charge"},
                  "net": _money(it.get("amount"))} for i, it in enumerate(bill["items"], 1)]
        total = bill.get("bill_total") or bill.get("line_total")
    else:
        items = [{"sequence": 1, "productOrService": {"text": "Estimated cost of treatment"}, "net": _money(c.get("estimate"))}]
        total = c.get("estimate")
    dx_text = c.get("diagnosis") or ""
    codes = list(dict.fromkeys(_ICD.findall(dx_text)))
    dx = {"coding": [{"system": ICD10, "code": k} for k in codes], "text": dx_text} if codes else {"text": dx_text or "not stated"}
    claim = _entry({
        "resourceType": "Claim", "meta": {"profile": [PROFILE["claim"]]},
        "identifier": [{"system": "urn:codingict:tpa-claim", "value": c["id"]}],
        "status": "active",
        "type": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/claim-type", "code": "institutional"}]},
        "use": use, "patient": _ref(patient), "created": _iso(c.get("created")),
        "insurer": _ref(insurer), "provider": _ref(provider),
        "priority": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/processpriority", "code": "normal"}]},
        "insurance": [{"sequence": 1, "focal": True, "coverage": _ref(coverage)}],
        "item": items,
        "diagnosis": [{"sequence": 1, "diagnosisCodeableConcept": dx,
                       "type": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/ex-diagnosistype",
                                             "code": "discharge" if use == "claim" else "admitting"}]}]}],
        "total": _money(total)})
    return {"resourceType": "Bundle", "id": str(uuid.uuid4()), "meta": {"profile": [PROFILE["bundle"]]},
            "identifier": {"system": "urn:codingict:nhcx-bundle", "value": f"{c['id']}-{use}"},
            "type": "collection", "timestamp": _iso(now or dt.datetime.now(dt.timezone.utc).timestamp()),
            "entry": [claim, patient, insurer, provider, coverage]}


def check(bundle: dict) -> list[str]:
    """Problems against the ClaimBundle and Claim profiles' required elements, and references that do not resolve."""
    p: list[str] = []
    if bundle.get("resourceType") != "Bundle":
        return ["not a FHIR Bundle"]
    if bundle.get("type") != "collection":
        p.append("Bundle.type must be 'collection'")
    entries = bundle.get("entry") or []
    urls = {e.get("fullUrl"): e.get("resource") or {} for e in entries}
    if any(not e.get("fullUrl") or "/_history/" in e["fullUrl"] for e in entries):
        p.append("every entry needs a fullUrl that is not version-specific")
    claims = [e["resource"] for e in entries if (e.get("resource") or {}).get("resourceType") == "Claim"]
    if not claims:
        p.append("the bundle holds no Claim")

    def resolves(ref: dict | None, *types: str) -> bool:
        r = urls.get((ref or {}).get("reference"))
        return bool(r) and (not types or r.get("resourceType") in types)

    for cl in claims:
        for f in ("identifier", "status", "type", "use", "patient", "created", "insurer", "provider", "priority",
                  "insurance", "item", "diagnosis"):
            if not cl.get(f):
                p.append(f"Claim.{f} is required")
        if cl.get("status") and cl["status"] not in ("active", "cancelled", "draft", "entered-in-error"):
            p.append("Claim.status is not a FinancialResourceStatus code")
        if cl.get("use") and cl["use"] not in USES:
            p.append("Claim.use must be claim, preauthorization or predetermination")
        for f, types in (("patient", ("Patient",)), ("insurer", ("Organization",)),
                         ("provider", ("Practitioner", "PractitionerRole", "Organization"))):
            if cl.get(f) and not resolves(cl[f], *types):
                p.append(f"Claim.{f} does not point to a {'/'.join(types)} in the bundle")
        for i in cl.get("insurance") or []:
            if "sequence" not in i or "focal" not in i or not resolves(i.get("coverage"), "Coverage"):
                p.append("each Claim.insurance needs sequence, focal and a Coverage in the bundle")
        for it in cl.get("item") or []:
            if "sequence" not in it or not it.get("productOrService"):
                p.append("each Claim.item needs sequence and productOrService")
        for d in cl.get("diagnosis") or []:
            if "sequence" not in d or not (d.get("diagnosisCodeableConcept") or d.get("diagnosisReference")) or not d.get("type"):
                p.append("each Claim.diagnosis needs sequence, a diagnosis and a type")
        dx_codes = [c for d in cl.get("diagnosis") or [] for c in (d.get("diagnosisCodeableConcept") or {}).get("coding") or []]
        if cl.get("diagnosis") and not dx_codes:
            p.append("warning: the diagnosis is text only; NHCX payers expect an ICD-10 code")
    return p
