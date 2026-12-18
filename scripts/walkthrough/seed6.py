"""Fill the local, throw-away workspace with synthetic work to film (see record6.py). It mirrors the live demo: the same
coding flow (demo_flow.json), the showcase, and only notes whose path needs no new AI answer. Everything is fictional and
stays on this machine. Run it against a backend started on an empty CODINGICT_ARTIFACTS, then set the market:

    python scripts/walkthrough/seed6.py scripts/walkthrough/demo_flow.json
    curl -X POST localhost:8000/market -H 'content-type: application/json' -d '{"market": "IN"}'
"""
import json
import sys
import urllib.request

API = "http://localhost:8000"


def call(path, body=None, method=None, who=None):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode() if body is not None else None,
                                 method=method or ("POST" if body is not None else "GET"),
                                 headers={"content-type": "application/json", **({"x-user-email": who} if who else {})})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return {"__error": e.code, "detail": e.read().decode()[:300]}


# 1. the coding flow exactly as the live demo has it, then the showcase (which adds its own copy with the AI step)
r = call("/flows/autonomous-coding", json.load(open(sys.argv[1])), method="PUT")
assert "__error" not in r, r
show = call("/showcase/reset", {})
print("showcase:", [(c["key"], c["got"]) for c in show["cases"]], [(c["key"], c["state"]) for c in show["claims"]])

# 2. three more notes the router itself sends to a coder (they never reach the AI step)
samples = {s["id"]: s for s in call("/samples")}
for sid in ("enc-10945", "enc-11760", "enc-10833"):
    out = call("/encounters", {"text": samples[sid]["text"], "flow_id": "showcase-coding"}, who="coder@demo.example")
    print(" ", sid, "->", out.get("status"), "| router", round((out.get("result") or {}).get("router_score") or 0, 3))

# 3. a coder approves two of them
waiting = call("/encounters?status=pending_review&limit=50")["items"]
low = [e for e in waiting if (e.get("router_score") or 1) < 0.9][:2]
for e in low:
    r = call(f"/encounters/{e['encounter_id']}/review", {"action": "approve"}, who="coder@demo.example")
    print("  approved by a coder:", e["encounter_id"], r.get("status") or r)

# 4. the figures by risk tier, and one assurance pass over the auto-coded claims
print("stp:", call("/stp/synthetic-v1", {}))
print("assurance:", json.dumps(call("/assurance/run", {}))[:200])


# 5. customer setup: written by one admin, reviewed by a second person, approved by a third
def record(kind, market, title, content):
    return {"kind": kind, "market": market, "title": title, "source": "customer onboarding sheet (fictional)",
            "effective_from": "2026-01-01", "content": content}


def publish(rec, stop_at=None):
    d = call("/customer-config/drafts", {"record": rec, "acting_as": "asha.admin@demo.example"})
    if "__error" in d:
        return d
    ref = d["record_id"]
    r = call(f"/customer-config/{ref}/submit-review", {"acting_as": "meera.lead@demo.example"})
    if stop_at == "review" or "__error" in r:
        return {"state": "in review", "ref": ref, **({"err": r} if "__error" in r else {})}
    r = call(f"/customer-config/{ref}/approve", {"acting_as": "ravi.admin@demo.example"})
    if "__error" in r:
        return r
    r = call(f"/customer-config/{ref}/publish", {"acting_as": "ravi.admin@demo.example"})
    return {"state": r.get("status") or r.get("state") or r, "ref": ref}


print(publish(record("provider", "IN", "Sunrise Multispeciality Hospital (fictional)", {
    "name": "Sunrise Multispeciality Hospital (fictional)", "registration_no": "ROHINI-0000000",
    "specialty": "Multispeciality"})))
print(publish(record("provider", "IN", "Lakeview Day Care Centre (fictional)", {
    "name": "Lakeview Day Care Centre (fictional)", "registration_no": "ROHINI-0000001", "specialty": "Day care surgery"})))
print(publish(record("payer", "IN", "Suraksha General Insurance (fictional)", {
    "name": "Suraksha General Insurance (fictional)", "plan_types": ["Group mediclaim", "Retail indemnity"]})))
print(publish(record("payer", "IN", "Arogya TPA Services (fictional)", {
    "name": "Arogya TPA Services (fictional)", "aliases": ["Arogya TPA"], "plan_types": ["Third-party administrator"]})))
print(publish(record("convention", "IN", "Behavioural health is always reviewed", {
    "type": "never_auto_code", "code_prefixes": ["F"],
    "reason": "Behavioural health codes are always confirmed by a coder here", "queue": "behavioural"})))
print(publish(record("convention", "IN", "Work injuries go to a specialist", {
    "type": "review_when_note_mentions", "phrases": ["workers compensation", "work injury"],
    "reason": "Work-related injuries are billed to a different payer"}), stop_at="review"))
