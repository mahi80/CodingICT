"""Self-training: the system makes its own training data from notes nobody labelled, and may adopt the result only through the gate.

One round:
  1 pseudo-label   for each unlabeled note, take the codes only when everything agrees: the transformer alone, the TF-IDF model
                   alone and the blend give the same final codes and E/M level, no guideline rule raised a flag, and the router
                   would auto-code it. Anything else is left out, not guessed.
  2 hard cases     labelled notes where the two models disagree (and coder-corrected feedback) are repeated `hard_weight` times, so
                   the next fit spends its effort where the system is weakest.
  3 refit          the TF-IDF model is refitted on train + pseudo-labelled + repeated hard cases (cheap, CPU only). The blend, threshold
                   and router are searched again on DEV, exactly as in normal training.
  4 frozen scorer  the TEST split is never used to label, repeat, tune or choose. It only scores base and candidate, and
                   rl.promotion_decision decides. Notes found in dev/test are dropped from the unlabeled pool first.
Limits: the transformer is not refitted here (that needs a GPU for any real size). With synthetic data the pseudo-label precision is
measurable because the hidden gold exists; with real data it is not, and the gate on coder-labelled data is the only judge.
"""
from __future__ import annotations

import copy
import hashlib

import numpy as np

from .automl import search_blend
from .models.baseline import TfidfCoder
from .pipeline import CodingPipeline
from .router import Router
from .synth import Encounter
from .validate import guard_path


def _f(x) -> str:
    return "n/a" if x is None else f"{x:.4f}"


def _h(t: str) -> str:
    return hashlib.sha1(" ".join(t.split()).encode(), usedforsecurity=False).hexdigest()


def _final(pipe: CodingPipeline, text: str, p_t: np.ndarray, p_b: np.ndarray) -> tuple[frozenset, str | None]:
    a = pipe.assemble(text, p_t, p_b)
    return frozenset(a["rules"].codes), a["em"]


def pseudo_label(pipe: CodingPipeline, texts: list[str]) -> tuple[list[Encounter], dict]:
    """Encounters labelled by the system itself, only where models, rules and router all agree."""
    pt, pb = pipe.transformer.predict_proba(texts), pipe.baseline.predict_proba(texts)
    keep: list[Encounter] = []
    why = {"flagged_by_rules": 0, "models_disagree": 0, "router_would_review": 0, "no_codes": 0}
    for i, t in enumerate(texts):
        a = pipe.assemble(t, pt[i], pb[i])
        if a["rules"].flags:
            why["flagged_by_rules"] += 1
            continue
        both = {_final(pipe, t, pt[i], pt[i]), _final(pipe, t, pb[i], pb[i]), (frozenset(a["rules"].codes), a["em"])}
        if len(both) != 1:
            why["models_disagree"] += 1
            continue
        if not a["rules"].codes:
            why["no_codes"] += 1
            continue
        if pipe.router is not None:
            r = pipe.route(pipe.combine(pt[i], pb[i]), a["rules"], a["features"], pt[i], pb[i], text=t)
            if r["decision"] != "auto":
                why["router_would_review"] += 1
                continue
        keep.append(Encounter(id=f"st-{_h(t)[:10]}", specialty="", patient_type="",
                              preventive=a["em"] is None, text=t, concepts=list(a["concepts"]), codes=list(a["rules"].codes),
                              em=a["em"]))
    return keep, {"offered": len(texts), "accepted": len(keep), "left_out": why}


def hard_cases(pipe: CodingPipeline, encs: list[Encounter]) -> list[Encounter]:
    """Labelled notes where the transformer and the TF-IDF model reach different final codes or E/M level."""
    texts = [e.text for e in encs]
    pt, pb = pipe.transformer.predict_proba(texts), pipe.baseline.predict_proba(texts)
    return [e for i, e in enumerate(encs) if _final(pipe, e.text, pt[i], pt[i]) != _final(pipe, e.text, pb[i], pb[i])]


def _claim_ok(pipe: CodingPipeline, encs: list[Encounter], synthetic: bool) -> np.ndarray:
    a = pipe.assemble_batch([e.text for e in encs])
    return np.array([set(x["rules"].codes) == set(e.codes) and (x["em"] == e.em if (synthetic or e.em) else True)
                     for x, e in zip(a, encs)])


def improve(base: CodingPipeline, train: list[Encounter], dev: list[Encounter], test: list[Encounter], unlabeled: list[str],
            feedback: list[Encounter] | None = None, hard_weight: int = 3, target: float = 0.98, router_margin: float = 0.0, synthetic: bool = True,
            gold_for_unlabeled: dict[str, Encounter] | None = None, log=print) -> tuple[CodingPipeline, dict]:
    from .rl import promotion_decision
    from .train import claim_correct, evaluate_claims
    seen = {_h(e.text) for e in dev} | {_h(e.text) for e in test}
    pool = [t for t in dict.fromkeys(unlabeled) if _h(t) not in seen]
    log(f"unlabeled pool {len(pool)} notes ({len(unlabeled) - len(pool)} dropped: duplicates or present in dev/test)")
    pseudo, pl_info = pseudo_label(base, pool)
    if gold_for_unlabeled:   # synthetic only: the hidden truth lets us measure how good the self-made labels are
        g = [gold_for_unlabeled[e.text] for e in pseudo if e.text in gold_for_unlabeled]
        pl_info["precision_vs_hidden_gold"] = (float(np.mean([set(e.codes) == set(x.codes) and e.em == x.em
                                                              for e, x in zip(pseudo, g)])) if g else None)
    hard = hard_cases(base, train) + list(feedback or [])
    log(f"pseudo-labelled {len(pseudo)}/{len(pool)}; hard cases repeated x{hard_weight}: {len(hard)}")
    aug = train + pseudo + hard * max(0, hard_weight - 1)
    texts = [e.text for e in aug]
    labels = base.labels
    new_base = TfidfCoder.fit(texts, [e.concepts for e in aug], labels)
    cand = copy.copy(base)
    cand.baseline = new_base
    dtexts = [e.text for e in dev]
    pt_dev, pb_dev = cand.transformer.predict_proba(dtexts), new_base.predict_proba(dtexts)
    blend = search_blend(pt_dev, pb_dev, labels, dtexts, [set(e.codes) for e in dev], [set(e.concepts) for e in dev], log=log)
    cand.blend, cand.threshold = blend["blend"], blend["threshold"]
    dev_a = cand.assemble_batch(dtexts, pt_dev, pb_dev)
    y = np.array([claim_correct(e, a["rules"].codes, a["em"], synthetic or e.em is not None) for e, a in zip(dev, dev_a)], dtype=int)
    cand.router, _ = Router.fit([a["features"] for a in dev_a], y, np.array([bool(a["rules"].flags) for a in dev_a]),
                             min(0.999, target + router_margin))   # fit a little stricter; the gate still judges against `target`

    code_labels = sorted({c for e in test for c in e.codes})
    ev_new = evaluate_claims(cand, test, cand.assemble_batch([e.text for e in test]), code_labels, target, synthetic)
    ev_old = evaluate_claims(base, test, base.assemble_batch([e.text for e in test]), code_labels, target, synthetic)
    hard_test = hard_cases(base, test)       # the frozen scorer's hard slice, chosen by the OLD model, never trained on
    cmp = {"test_claim_accuracy": {"base": ev_old["pipeline_claim_accuracy"], "new": ev_new["pipeline_claim_accuracy"]},
           "test_automation_rate": {"base": ev_old["routing"]["automation_rate"], "new": ev_new["routing"]["automation_rate"]},
           "test_auto_accuracy": {"base": ev_old["routing"]["auto_accuracy"], "new": ev_new["routing"]["auto_accuracy"]},
           "feedback_holdout_claim_accuracy": {   # the gate's second check: the hard slice of the frozen test set
               "base": float(_claim_ok(base, hard_test, synthetic).mean()) if hard_test else float("nan"),
               "new": float(_claim_ok(cand, hard_test, synthetic).mean()) if hard_test else float("nan")}}
    if not hard_test:
        cmp["feedback_holdout_claim_accuracy"] = {"base": 1.0, "new": 1.0}
    decision = promotion_decision(cmp, ev_new["routing"], target)
    report = {"pseudo_labels": pl_info, "hard_cases": len(hard), "hard_weight": hard_weight, "router_margin": router_margin, "train_size": len(aug),
              "blend": {k: blend[k] for k in ("blend", "threshold")}, "comparison": cmp, "decision": decision,
              "hard_test_slice": len(hard_test)}
    for k, v in cmp.items():
        log(f"  {k:34s} base {_f(v['base'])} -> new {_f(v['new'])}")
    log(f"promotion gate: {decision}")
    return cand, report


def main() -> None:
    import argparse
    import json
    import shutil
    import time
    from pathlib import Path

    from .synth import generate, load_jsonl
    from .train import staged_output, write_samples

    ap = argparse.ArgumentParser(description="One self-training round on synthetic data, scored by the frozen test split and the promotion gate")
    ap.add_argument("--base", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--unlabeled", type=int, default=4000, help="how many fresh synthetic notes to self-label (their labels are hidden)")
    ap.add_argument("--seed", type=int, default=101)
    ap.add_argument("--hard-weight", type=int, default=3)
    ap.add_argument("--margin", type=float, default=0.0, help="fit the router this much stricter than the target (the gate still uses the target)")
    ap.add_argument("--champion", type=Path, default=None)
    a = ap.parse_args()
    if a.out.resolve() == a.base.resolve():
        raise SystemExit("--out must differ from --base: refusing to overwrite the live model")
    guard_path(a.base / "data" / "test.jsonl")
    t0 = time.time()
    base = CodingPipeline.load(a.base / "model")
    rep = json.loads((a.base / "report.json").read_text())
    if not (rep.get("dataset") or {}).get("synthetic"):
        raise SystemExit("This command regenerates synthetic training data, so it only runs on a synthetic model. "
                         "For real data, use the normal training command with --feedback.")
    ds = rep["dataset"]
    encs = generate(ds["train"] + ds["dev"] + ds["test"], seed=7)
    train = encs[: ds["train"]]
    dev, test = load_jsonl(a.base / "data" / "dev.jsonl"), load_jsonl(a.base / "data" / "test.jsonl")
    if [e.text for e in encs[ds["train"]: ds["train"] + 3]] != [e.text for e in dev[:3]]:
        raise SystemExit("regenerated training data does not line up with this model's dev split")
    fresh = generate(a.unlabeled, seed=a.seed)
    target = (rep.get("routing") or {}).get("target_precision", 0.98)
    cand, report = improve(base, train, dev, test, [e.text for e in fresh], hard_weight=a.hard_weight, target=target, router_margin=a.margin,
                           gold_for_unlabeled={e.text: e for e in fresh})
    promoted = report["decision"] == "promoted"
    with staged_output(a.out) as out:
        cand.automl = {**(base.automl or {}), "self_training": report}
        cand.save(out / "model")
        shutil.copytree(a.base / "data", out / "data", dirs_exist_ok=True)
        write_samples(test, out)
        (out / "report.json").write_text(json.dumps({**rep, "self_training": report, "train_seconds": round(time.time() - t0, 1)}, indent=2))
    if promoted and a.champion:
        from .releases import gate_passed
        print(gate_passed(a.champion, a.out, "self-training", "self-training round passed the offline promotion gate",
                          {"gate": report["decision"]}, base=a.base.name))
    print(f"{'promoted' if promoted else 'not promoted'}: {report['decision']}  ({round(time.time() - t0)}s) -> {a.out}")


if __name__ == "__main__":
    main()
