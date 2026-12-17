"""How often does the LLM second opinion catch a corrupted claim? (synthetic notes only)

    OPENROUTER_API_KEY=... CODINGICT_LLM_PROVIDER=openrouter python experiments/llm_audit.py --n 20
"""
import argparse
import json
import random

from codingict.codes import ICD10
from codingict.llm import LLMSettings, review_codes
from codingict.synth import generate

ap = argparse.ArgumentParser()
ap.add_argument("--n", type=int, default=20)
ap.add_argument("--provider", default=None)
args = ap.parse_args()
s = LLMSettings.from_env(args.provider)
rng = random.Random(0)
rows = []
for i, e in enumerate(generate(args.n, seed=77)):
    corrupt = i % 2 == 1
    codes = list(e.codes)
    if corrupt:  # add a plausible but undocumented diagnosis
        codes.append(rng.choice([c for c in ICD10 if c not in codes and c[0] in "EIJMF"]))
    try:
        v = review_codes(e.text, codes, e.em, s)
        rows.append({"corrupt": corrupt, "agree": v["agree"], "unsupported": v.get("unsupported_codes")})
    except Exception as ex:  # count as "send to human"
        rows.append({"corrupt": corrupt, "agree": False, "error": str(ex)[:100]})
clean = [r for r in rows if not r["corrupt"]]
bad = [r for r in rows if r["corrupt"]]
out = {"model": s.model, "n": len(rows),
       "clean_claims_accepted": sum(r["agree"] for r in clean) / max(1, len(clean)),
       "corrupted_claims_caught": sum(not r["agree"] for r in bad) / max(1, len(bad)),
       "errors": sum("error" in r for r in rows)}
print(json.dumps(out, indent=2))
