"""M11 study scoring: score frozen predictions against an independently adjudicated gold set, as pre-registered.

The partner can rerun this script themselves. It needs no note text, only codes. It refuses to score when:
- the gold file is not the frozen split named in the pre-registration (sha256);
- the predictions come from a model other than the pre-registered fingerprint;
- the pre-registration is dated after the predictions were frozen;
- a gold or prediction encounter is missing or duplicated.
Results on synthetic data are marked `counts_as_validation: false`.

    python -m codingict.validate.study --prereg prereg.json --gold gold.jsonl --pred predictions.jsonl [--out r.json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

from .adjudication import _codes, _records

Z95 = 1.959963984540054
NOT_SCORED = ["evidence-span correctness", "documentation-query precision"]
REQUIRED = ("study_id", "registered_on", "frozen_split_sha256", "model_fingerprint", "predictions_frozen_on",
            "primary_bar", "selective_risk_ceiling", "min_per_specialty", "specialties")


class StudyError(ValueError):
    """The inputs do not match the pre-registration; nothing is scored."""


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def wilson(k: int, n: int) -> list[float] | None:
    """95% Wilson score interval for k successes in n."""
    if n == 0:
        return None
    p = k / n
    d = 1 + Z95 ** 2 / n
    c = (p + Z95 ** 2 / (2 * n)) / d
    h = Z95 * math.sqrt(p * (1 - p) / n + Z95 ** 2 / (4 * n * n)) / d
    return [round(max(0.0, c - h), 4), round(min(1.0, c + h), 4)]


def _rate(k: int, n: int) -> dict:
    return {"k": k, "n": n, "rate": round(k / n, 4) if n else None, "ci95": wilson(k, n)}


def _family(code: str) -> str:
    return code.replace(".", "")[:3]


def kappa(a: list[bool], b: list[bool]) -> float | None:
    """Cohen's kappa for two raters' yes/no labels on the same items."""
    n = len(a)
    if n == 0:
        return None
    po = sum(x == y for x, y in zip(a, b, strict=True)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    return None if pe == 1 else round((po - pe) / (1 - pe), 4)


def _micro(rows: list[dict]) -> tuple[int, int, int]:
    tp = sum(len(r["pred"] & r["gold"]) for r in rows)
    return tp, sum(len(r["pred"]) for r in rows), sum(len(r["gold"]) for r in rows)


def _pr_with_ci(rows: list[dict], reps: int = 1000, seed: int = 11) -> dict:
    """Micro precision and recall, with 95% intervals from an encounter-level bootstrap (codes cluster by chart)."""
    tp, np_, ng = _micro(rows)
    out = {"precision": round(tp / np_, 4) if np_ else None, "recall": round(tp / ng, 4) if ng else None}
    if not rows:
        return out | {"precision_ci95": None, "recall_ci95": None}
    rnd = random.Random(seed)
    ps, rs = [], []
    for _ in range(reps):
        t, p, g = _micro([rows[rnd.randrange(len(rows))] for _ in rows])
        if p:
            ps.append(t / p)
        if g:
            rs.append(t / g)

    def ci(xs):
        if not xs:
            return None
        xs.sort()
        return [round(xs[int(0.025 * (len(xs) - 1))], 4), round(xs[int(0.975 * (len(xs) - 1))], 4)]
    return out | {"precision_ci95": ci(ps), "recall_ci95": ci(rs)}


def _endpoints(rows: list[dict], ceiling: float) -> dict:
    exact = sum(r["exact"] for r in rows)
    em_rows = [r for r in rows if r["gold_em"]]
    auto = [r for r in rows if r["automated"]]
    false_accept = sum(not r["exact"] for r in auto)
    fa = _rate(false_accept, len(auto))
    return {
        "encounters": len(rows),
        "claim_exact_match": _rate(exact, len(rows)),
        "codes": _pr_with_ci(rows),
        "em_agreement": _rate(sum(r["pred_em"] == r["gold_em"] for r in em_rows), len(em_rows)),
        "automation_rate": _rate(len(auto), len(rows)),
        "false_accept_rate": fa,
        "within_selective_risk_ceiling": None if fa["ci95"] is None else fa["ci95"][1] <= ceiling,
    }


def _inter_coder(gold: list[dict]) -> dict:
    both = [g for g in gold if g["coder1"] and g["coder2"]]
    fams = sorted({_family(c) for g in both for c in g["coder1"] | g["coder2"]})
    per = {}
    for f in fams:
        a = [any(_family(c) == f for c in g["coder1"]) for g in both]
        b = [any(_family(c) == f for c in g["coder2"]) for g in both]
        if sum(a) + sum(b) >= 10:
            per[f] = kappa(a, b)
    return {"claim_exact_match": _rate(sum(g["coder1"] == g["coder2"] for g in both), len(both)),
            "kappa_by_family": per,
            "note": "The ceiling a system can be judged against: two independent credentialed coders before "
                    "adjudication. Families with fewer than 10 positive labels are not reported."}


def _load_gold(path: Path) -> list[dict]:
    out, seen = [], set()
    for i, r in enumerate(_records(path)):
        eid = str(r.get("encounter_id") or "").strip()
        if not eid or eid in seen:
            raise StudyError(f"gold record {i}: encounter_id missing or duplicated")
        seen.add(eid)
        c1, c2 = set(_codes(r.get("coder1_codes"))), set(_codes(r.get("coder2_codes")))
        final = set(_codes(r.get("adjudicated_codes"))) or (c1 if c1 == c2 else set())
        if not final:
            raise StudyError(f"gold record {eid}: no adjudicated codes (coders disagree or none supplied)")
        if c1 and c2 and c1 != c2 and not str(r.get("disagreement_reason") or "").strip():
            raise StudyError(f"gold record {eid}: coders disagree and disagreement_reason is missing")
        out.append({"encounter_id": eid, "specialty": str(r.get("specialty") or "unspecified"), "gold": final,
                    "gold_em": (str(r.get("adjudicated_em") or "").strip() or None), "coder1": c1, "coder2": c2,
                    "synthetic": bool(r.get("synthetic"))})
    return out


def _load_pred(path: Path, fingerprint: str) -> dict[str, dict]:
    out = {}
    for i, r in enumerate(_records(path)):
        eid = str(r.get("encounter_id") or "").strip()
        if not eid or eid in out:
            raise StudyError(f"prediction {i}: encounter_id missing or duplicated")
        if str(r.get("model_fingerprint") or "") != fingerprint:
            raise StudyError(f"prediction {eid}: model fingerprint is not the pre-registered {fingerprint}")
        out[eid] = {"codes": set(_codes(r.get("codes"))), "em": (str(r.get("em") or "").strip() or None),
                    "automated": bool(r.get("automated"))}
    return out


def score(prereg_path: Path, gold_path: Path, pred_path: Path) -> dict:
    pre = json.loads(Path(prereg_path).read_text(encoding="utf-8"))
    missing = [k for k in REQUIRED if k not in pre]
    if missing:
        raise StudyError(f"pre-registration is missing: {', '.join(missing)}")
    if date.fromisoformat(pre["registered_on"]) > date.fromisoformat(pre["predictions_frozen_on"]):
        raise StudyError("pre-registration is dated after the predictions were frozen")
    if sha256(gold_path) != pre["frozen_split_sha256"]:
        raise StudyError("gold file is not the pre-registered frozen split (sha256 differs)")
    gold = _load_gold(gold_path)
    pred = _load_pred(pred_path, pre["model_fingerprint"])
    absent = [g["encounter_id"] for g in gold if g["encounter_id"] not in pred]
    extra = sorted(set(pred) - {g["encounter_id"] for g in gold})
    if absent or extra:
        raise StudyError(f"predictions do not cover the split exactly: {len(absent)} missing, {len(extra)} extra")

    rows = []
    for g in gold:
        p = pred[g["encounter_id"]]
        rows.append(g | {"pred": p["codes"], "pred_em": p["em"], "automated": p["automated"],
                         "exact": p["codes"] == g["gold"] and (g["gold_em"] is None or p["em"] == g["gold_em"])})

    ceiling = float(pre["selective_risk_ceiling"])
    bar = pre["primary_bar"]
    by_spec = defaultdict(list)
    for r in rows:
        by_spec[r["specialty"]].append(r)
    specialties = {}
    for s in pre["specialties"]:
        ep = _endpoints(by_spec.get(s, []), ceiling)
        cm = ep["claim_exact_match"]
        enough = ep["encounters"] >= int(pre["min_per_specialty"])
        judged = cm["ci95"][0] if bar.get("on") == "lower_95" and cm["ci95"] else cm["rate"]
        ep["meets_primary_bar"] = (judged is not None and judged >= float(bar["claim_exact_match"])) if enough else None
        ep["reportable"] = enough
        specialties[s] = ep
    unregistered = sorted(set(by_spec) - set(pre["specialties"]))

    families = defaultdict(list)
    for r in rows:
        for f in {_family(c) for c in r["gold"] | r["pred"]}:
            families[f].append({"pred": {c for c in r["pred"] if _family(c) == f},
                                "gold": {c for c in r["gold"] if _family(c) == f}})
    synthetic = pre.get("data_source") == "synthetic" or any(g["synthetic"] for g in gold)
    return {
        "study_id": pre["study_id"],
        "registered_on": pre["registered_on"],
        "model_fingerprint": pre["model_fingerprint"],
        "frozen_split_sha256": pre["frozen_split_sha256"],
        "counts_as_validation": not synthetic,
        "note": ("Synthetic data: a dry run of the scoring, never validation." if synthetic else
                 "Scored as pre-registered. Results below the bar are reported as they are."),
        "primary_bar": bar,
        "selective_risk_ceiling": ceiling,
        "overall": _endpoints(rows, ceiling),
        "specialties": specialties,
        "unregistered_specialties": unregistered,
        "code_families": {f: _pr_with_ci(v, reps=200) | {"encounters": len(v)}
                          for f, v in sorted(families.items()) if len(v) >= 30},
        "inter_coder": _inter_coder(gold),
        "not_scored_here": NOT_SCORED,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--prereg", required=True, type=Path)
    ap.add_argument("--gold", required=True, type=Path)
    ap.add_argument("--pred", required=True, type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    try:
        result = score(a.prereg, a.gold, a.pred)
    except StudyError as e:
        print(f"not scored: {e}", file=sys.stderr)
        return 2
    text = json.dumps(result, indent=2)
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
