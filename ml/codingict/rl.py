"""Learning from coder feedback with GRPO (Group Relative Policy Optimization).

Supervised training teaches the transformer to match *concept* labels. What
billing cares about is the *final claim*, which comes out of the
non-differentiable guideline rules. GRPO optimises the claim directly:

* **Policy**: the transformer's per-concept probabilities, treated as independent Bernoullis.
* **Rollouts**: for each coder-finalised encounter, sample a group of G concept sets.
* **Environment**: each sample goes through the ICD-10-CM rules and becomes a claim.
* **Reward**: agreement with the coder's final codes. Exact match scores 1. Otherwise
  tp / (tp + fp_weight*fp + fn), so an unsupported (billed but wrong) code costs
  more than a missed one.
* **Advantage**: group-relative, A = (r - mean(r_group)) / std(r_group). No value network is needed.
* **Update**: PPO-style clipped ratio, with a KL penalty to the frozen starting model
  so the policy doesn't forget what supervision taught it.

`python -m codingict.rl` runs the whole loop with no manual steps: GRPO on the
feedback, then AutoML recalibration (blend, threshold, router) on the dev split,
evaluation on test plus held-out feedback, and **promotion only if the new
version is not worse**.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import random
import shutil
import time
from pathlib import Path

import numpy as np
import torch
from torch import nn

from .automl import search_blend
from .data import load_feedback
from .validate import guard_path
from .models.transformer import TransformerCoder, _pad
from .pipeline import CodingPipeline
from .router import Router
from .rules import apply_guidelines, extract_facts
from .synth import Encounter, load_jsonl


def claim_reward(pred: set[str], gold: set[str], fp_weight: float = 2.0) -> float:
    if pred == gold:
        return 1.0
    tp, fp, fn = len(pred & gold), len(pred - gold), len(gold - pred)
    return tp / (tp + fp_weight * fp + fn) if (tp + fp + fn) else 1.0


def grpo_finetune(coder: TransformerCoder, encs: list[Encounter], group: int = 8, epochs: int = 3,
                  batch_size: int = 16, lr: float = 3e-5, clip: float = 0.2, kl_coef: float = 0.05,
                  inner_steps: int = 2, fp_weight: float = 2.0, seed: int = 11, log=print) -> dict:
    """Fine-tune `coder` in place. Returns a training log."""
    torch.manual_seed(seed)
    rng = random.Random(seed)
    model = coder.model
    ref = copy.deepcopy(model).eval()
    for p in ref.parameters():
        p.requires_grad_(False)
    labels = coder.labels
    X = [coder.vocab.encode(e.text, coder.cfg.max_len)[0] for e in encs]
    facts = [extract_facts(e.text) for e in encs]
    gold = [set(e.codes) for e in encs]
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=0.0)
    history = []
    for ep in range(epochs):
        order = list(range(len(encs)))
        rng.shuffle(order)
        rewards_ep, greedy_ep, kl_ep = [], [], []
        for b in range(0, len(order), batch_size):
            idx = order[b : b + batch_size]
            ids = _pad([X[i] for i in idx])
            model.eval()  # deterministic policy for rollouts (no dropout)
            with torch.no_grad():
                p_old = torch.sigmoid(model(ids)[0]).clamp(1e-5, 1 - 1e-5)  # (B, L)
                p_ref = torch.sigmoid(ref(ids)[0]).clamp(1e-5, 1 - 1e-5)
                samples = torch.bernoulli(p_old.unsqueeze(0).expand(group, -1, -1))  # (G, B, L)
                logp_old = (samples * p_old.log() + (1 - samples) * (1 - p_old).log()).sum(-1)  # (G, B)
            R = torch.zeros(group, len(idx))
            for g in range(group):
                for j, i in enumerate(idx):
                    concepts = {labels[k] for k in torch.nonzero(samples[g, j]).flatten().tolist()}
                    codes = set(apply_guidelines(concepts, **facts[i]).codes)
                    R[g, j] = claim_reward(codes, gold[i], fp_weight)
            for j, i in enumerate(idx):  # greedy (0.5) claim, for monitoring only
                concepts = {labels[k] for k in torch.nonzero(p_old[j] >= 0.5).flatten().tolist()}
                greedy_ep.append(float(set(apply_guidelines(concepts, **facts[i]).codes) == gold[i]))
            adv = (R - R.mean(0, keepdim=True)) / (R.std(0, keepdim=True) + 1e-6)  # group-relative
            rewards_ep.append(float(R.mean()))
            if float(R.std(0).max()) < 1e-6:
                continue  # every sample got the same reward: no learning signal in this batch
            model.train()
            for _ in range(inner_steps):
                p = torch.sigmoid(model(ids)[0]).clamp(1e-5, 1 - 1e-5)
                logp = (samples * p.log() + (1 - samples) * (1 - p).log()).sum(-1)  # (G, B)
                ratio = torch.exp(logp - logp_old)
                pg = -torch.min(ratio * adv, ratio.clamp(1 - clip, 1 + clip) * adv).mean()
                kl = (p * (p / p_ref).log() + (1 - p) * ((1 - p) / (1 - p_ref)).log()).sum(-1).mean()
                loss = pg + kl_coef * kl
                opt.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                opt.step()
            kl_ep.append(float(kl.detach()))
        h = {"epoch": ep + 1, "mean_sample_reward": float(np.mean(rewards_ep)) if rewards_ep else None,
             "greedy_claim_accuracy": float(np.mean(greedy_ep)) if greedy_ep else None,
             "kl_to_reference": float(np.mean(kl_ep)) if kl_ep else 0.0}
        history.append(h)
        log(f"  GRPO epoch {ep + 1}/{epochs}: sample reward {h['mean_sample_reward']:.4f}  "
            f"greedy claim acc {h['greedy_claim_accuracy']:.4f}  KL {h['kl_to_reference']:.4f}")
    model.eval()
    return {"history": history, "group": group, "epochs": epochs, "lr": lr, "clip": clip,
            "kl_coef": kl_coef, "fp_weight": fp_weight, "n_feedback": len(encs)}


def promotion_decision(cmp: dict, routing: dict, target: float, tolerance: float = 0.0) -> str:
    """The release gate (blueprint T-015): block promotion on any regression by default; the old champion stays live.

    `tolerance` is the only way to allow a drop, and it applies to every check (test accuracy,
    feedback holdout and auto-coded precision), never silently."""
    ok_test = cmp["test_claim_accuracy"]["new"] >= cmp["test_claim_accuracy"]["base"] - tolerance
    ok_fb = cmp["feedback_holdout_claim_accuracy"]["new"] >= cmp["feedback_holdout_claim_accuracy"]["base"] - tolerance
    ok_auto = (routing["auto_accuracy"] or 0) >= target - tolerance or routing["automation_rate"] == 0
    failed = [n for n, ok in [("test accuracy dropped", ok_test), ("feedback holdout dropped", ok_fb),
                              ("auto-coded precision below target", ok_auto)] if not ok]
    return "promoted" if not failed else "rejected: " + ", ".join(failed)


def _claim_acc(pipe: CodingPipeline, encs: list[Encounter], synthetic: bool) -> float:
    if not encs:
        return float("nan")
    a = pipe.assemble_batch([e.text for e in encs])
    ok = [set(x["rules"].codes) == set(e.codes) and (x["em"] == e.em if (synthetic or e.em) else True)
          for x, e in zip(a, encs)]
    return float(np.mean(ok))


def main() -> None:
    from .train import evaluate_claims, staged_output, write_samples

    ap = argparse.ArgumentParser(description="GRPO from coder feedback, then AutoML recalibration and gated promotion")
    ap.add_argument("--base", type=Path, required=True, help="base model version dir (artifacts/models/<name>)")
    ap.add_argument("--feedback", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--group", type=int, default=8)
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--lr", type=float, default=3e-5)
    ap.add_argument("--kl", type=float, default=0.05)
    ap.add_argument("--holdout", type=float, default=0.2, help="share of feedback kept for evaluation")
    ap.add_argument("--tolerance", type=float, default=0.0,
                    help="max allowed drop in claim accuracy and auto-coded precision (default 0: any regression blocks)")
    ap.add_argument("--champion", type=Path, default=None, help="champion.json to update when promoted")
    args = ap.parse_args()
    if args.out.resolve() == args.base.resolve():
        raise SystemExit("--out must differ from --base: refusing to overwrite the base (live) model in place")
    guard_path(args.base / "data" / "test.jsonl")
    t0 = time.time()

    base = CodingPipeline.load(args.base / "model")
    base_report = json.loads((args.base / "report.json").read_text())
    synthetic = bool(base_report.get("dataset", {}).get("synthetic"))
    target = base_report.get("routing", {}).get("target_precision", 0.98)
    dev = load_jsonl(args.base / "data" / "dev.jsonl")
    test = load_jsonl(args.base / "data" / "test.jsonl")
    fb = load_feedback(args.feedback)
    if len(fb) < 10:
        raise SystemExit(f"Need at least 10 coder-finalised encounters, have {len(fb)}")
    random.Random(5).shuffle(fb)
    n_hold = max(1, int(len(fb) * args.holdout))
    fb_hold, fb_train = fb[:n_hold], fb[n_hold:]
    print(f"feedback: {len(fb_train)} for GRPO, {len(fb_hold)} held out; dev {len(dev)}, test {len(test)}")

    # ---- GRPO on a copy of the transformer
    new = CodingPipeline.load(args.base / "model")
    print("GRPO fine-tuning the transformer policy on coder feedback...")
    rl_log = grpo_finetune(new.transformer, fb_train, group=args.group, epochs=args.epochs, lr=args.lr,
                           kl_coef=args.kl)

    # ---- AutoML recalibration on dev (blend, threshold, router)
    dev_texts = [e.text for e in dev]
    pt_dev, pb_dev = new.transformer.predict_proba(dev_texts), new.baseline.predict_proba(dev_texts)
    blend = search_blend(pt_dev, pb_dev, new.labels, dev_texts, [set(e.codes) for e in dev], [set(e.concepts) for e in dev])
    new.blend, new.threshold = blend["blend"], blend["threshold"]
    dev_a = new.assemble_batch(dev_texts, pt_dev, pb_dev)
    y = np.array([set(a["rules"].codes) == set(e.codes) and (a["em"] == e.em if (synthetic or e.em) else True)
                  for a, e in zip(dev_a, dev)], dtype=int)
    new.router, _ = Router.fit([a["features"] for a in dev_a], y, np.array([bool(a["rules"].flags) for a in dev_a]), target)

    # ---- evaluation + promotion gate
    test_a = new.assemble_batch([e.text for e in test])
    ev = evaluate_claims(new, test, test_a, sorted({c for e in test for c in e.codes}), target, synthetic)
    base_ev = evaluate_claims(base, test, base.assemble_batch([e.text for e in test]),
                              sorted({c for e in test for c in e.codes}), target, synthetic)
    cmp = {
        "test_claim_accuracy": {"base": base_ev["pipeline_claim_accuracy"], "new": ev["pipeline_claim_accuracy"]},
        "test_automation_rate": {"base": base_ev["routing"]["automation_rate"], "new": ev["routing"]["automation_rate"]},
        "test_auto_accuracy": {"base": base_ev["routing"]["auto_accuracy"], "new": ev["routing"]["auto_accuracy"]},
        "feedback_holdout_claim_accuracy": {"base": _claim_acc(base, fb_hold, synthetic), "new": _claim_acc(new, fb_hold, synthetic)},
    }
    decision = promotion_decision(cmp, ev["routing"], target, args.tolerance)
    promoted = decision == "promoted"
    for k, v in cmp.items():
        print(f"  {k:34s} base {v['base']:.4f}  ->  new {v['new']:.4f}")
    print(f"promotion gate: {decision}")

    with staged_output(args.out) as out:
        new.automl = {**(base.automl or {}), "blend": blend,
                      "router": {"selected": new.router.name, "leaderboard": new.router.leaderboard},
                      "rl": {**rl_log, "base": args.base.name, "comparison": cmp, "decision": decision}}
        new.save(out / "model")
        shutil.copytree(args.base / "data", out / "data", dirs_exist_ok=True)
        write_samples(test, out)
        from .train import prf
        report = {"claim_codes": {"automl_ensemble_plus_rules": prf([set(e.codes) for e in test],
                                                                    [set(a["rules"].codes) for a in test_a])},
                  "dataset": {**base_report.get("dataset", {}), "rl_feedback": len(fb)},
                  **ev, "transformer_threshold": new.threshold, "automl": new.automl,
                  "train_seconds": round(time.time() - t0, 1)}
        (out / "report.json").write_text(json.dumps(report, indent=2))
    if promoted and args.champion:
        args.champion.write_text(json.dumps({"model": args.out.name, "previous": args.base.name, "promoted_at": time.time(),
                                             "reason": "GRPO feedback update passed the promotion gate"}))
        print(f"champion -> {args.out.name}")
    print(f"done in {report['train_seconds']}s -> {args.out}")


if __name__ == "__main__":
    main()
