# Mediclaim Check

A public-facing helper for Indian health insurance buyers and policyholders. Upload a policy wording PDF (or paste its
text) and it shows, with the page and sentence for each point:

- room rent cap and whether proportionate deduction applies
- co-pay (all claims, by age, by zone, outside the network)
- waiting periods: first days, listed illnesses, pre-existing disease, maternity
- treatment limits (cataract, joint replacement and others), consumables, pre/post-hospitalisation days, restoration
- what was **not** found, as questions to ask the insurer in writing

Then "What would you pay?" runs six illustrative admissions (dengue, appendix, knee replacement, cataract, delivery,
angioplasty) through the policy for any room type, city and length of cover, and shows the insurer's share, your share
and every cut with its reason.

It is a separate app. It reuses CodingICT's policy calculator, extra rules and waiting-period check
(`ml/codingict/policy.py`, `policies/rules_extra.py`, `tpa/eligibility.py`) by import and never changes them.

## Run

```
cd advisor
pip install -r requirements.txt
uvicorn advisor.app:app --port 8100     # open http://localhost:8100
python -m pytest -q
```

Docker: `docker build -f advisor/Dockerfile -t mediclaim-check .` from the repository root.

## Limits (version 1)

- Term finding is rule-based on English wording; each value links to its sentence so the reader can check it. Unusual
  phrasing may be missed and is then reported as "not found". Scanned PDFs need the text pasted.
- Bills in the scenarios are invented round figures, not any hospital's tariff.
- Not insurance advice and not a claim decision. Files are read in memory and not stored.

## Before charging users

- Legal view on IRDAI rules: explaining a policy a person holds is different from recommending which policy to buy for a fee
  (intermediary rules may apply to the latter).
- Consent and privacy notice under the Digital Personal Data Protection Act; host in India.
- Payments (₹100/month) through a licensed payment gateway.

## Next

Hindi and other Indian languages; compare two policies side by side; an optional LLM read of the wording (on-premise or
with consent) checked against the rule-based finds; real tariff ranges by city with sources; a "before admission" checklist
tailored to the user's hospital and treatment.
