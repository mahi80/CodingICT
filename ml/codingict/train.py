"""Train every component, evaluate on a held-out test set and write artifacts.

    python -m codingict.train --out artifacts --n 12000

Splits: 2/3 train (neural model + baseline), 1/6 dev (router + thresholds),
1/6 test (all reported numbers). Nothing tuned on test.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import time
import uuid
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from .codes import ICD_CODES
from .models.baseline import TfidfCoder
from .models.transformer import TransformerCoder, TransformerConfig
from .pipeline import CodingPipeline
from .router import DEFAULT_CHARGE_CAP, Router
from .rules import apply_guidelines, extract_facts
from .safety import CODE_SET
from .automl import search_blend
from .data import load_dataset, load_feedback, load_unlabeled
from .models.jepa import pretrain_jepa
from .text import Vocab
from .synth import CONCEPT_LABELS, Encounter, generate, save_jsonl
from .validate import guard_path

DEFAULT_OUT = Path(__file__).resolve().parents[2] / "artifacts" / "models" / "synthetic-v1"


# --------------------------------------------------------------------------- metrics
def prf(gold: list[set], pred: list[set]) -> dict:
    tp = sum(len(g & p) for g, p in zip(gold, pred))
    fp = sum(len(p - g) for g, p in zip(gold, pred))
    fn = sum(len(g - p) for g, p in zip(gold, pred))
    micro_p = tp / (tp + fp) if tp + fp else 0.0
    micro_r = tp / (tp + fn) if tp + fn else 0.0
    micro_f = 2 * micro_p * micro_r / (micro_p + micro_r) if micro_p + micro_r else 0.0
    per = defaultdict(lambda: [0, 0, 0])
    for g, p in zip(gold, pred):
        for c in g & p:
            per[c][0] += 1
        for c in p - g:
            per[c][1] += 1
        for c in g - p:
            per[c][2] += 1
    f1s = []
    for c, (t, f_p, f_n) in per.items():
        if t + f_n == 0:
            continue
        f1s.append(2 * t / (2 * t + f_p + f_n))
    return {"micro_precision": micro_p, "micro_recall": micro_r, "micro_f1": micro_f,
            "macro_f1": float(np.mean(f1s)) if f1s else 0.0,
            "exact_match": float(np.mean([g == p for g, p in zip(gold, pred)]))}


def sets_at(probs: np.ndarray, labels: list[str], thr: float) -> list[set]:
    return [{labels[j] for j in np.where(row >= thr)[0]} for row in probs]


def best_threshold(probs: np.ndarray, labels: list[str], gold: list[set]) -> float:
    grid = np.arange(0.2, 0.81, 0.05)
    scores = [prf(gold, sets_at(probs, labels, t))["micro_f1"] for t in grid]
    return float(grid[int(np.argmax(scores))])


def claim_correct(enc: Encounter, codes: list[str], em: str | None, check_em: bool = True) -> bool:
    """Claim is right when every code matches; E/M too when the gold label has one."""
    return set(codes) == set(enc.codes) and (not check_em or em == enc.em)


def calibration(scores: np.ndarray, correct: np.ndarray, bins: int = 10) -> dict:
    """How far the router's P(claim correct) is from the observed rate (blueprint section 12/14)."""
    scores, correct = np.asarray(scores, float), np.asarray(correct, float)
    edges = np.linspace(0, 1, bins + 1)
    idx = np.clip(np.digitize(scores, edges[1:-1]), 0, bins - 1)
    rel, ece = [], 0.0
    for b in range(bins):
        m = idx == b
        if m.any():
            conf, acc = float(scores[m].mean()), float(correct[m].mean())
            ece += m.mean() * abs(conf - acc)
            rel.append({"bin": f"{edges[b]:.1f}-{edges[b + 1]:.1f}", "n": int(m.sum()), "mean_score": conf, "accuracy": acc})
    return {"ece": float(ece), "brier": float(np.mean((scores - correct) ** 2)), "reliability": rel}


from . import stp as _stp  # noqa: E402


def evaluate_claims(pipe: CodingPipeline, encs: list[Encounter], assembled: list[dict], code_labels: list[str],
                    target_precision: float, synthetic: bool) -> dict:
    """Claim accuracy, routing curves, per-specialty and per-code results for assembled encounters."""
    use_em = lambda e: synthetic or e.em is not None
    em_pairs = [(a["em"], e.em) for a, e in zip(assembled, encs) if use_em(e)]
    correct = np.array([claim_correct(e, a["rules"].codes, a["em"], use_em(e)) for e, a in zip(encs, assembled)])
    hard = np.array([bool(a["rules"].flags) for a in assembled])
    router = pipe.router
    scores = router.score([a["features"] for a in assembled])
    bars = np.array([router.effective_bar(a["rules"].codes) for a in assembled], dtype=float)
    auto = (scores >= bars) & ~hard

    curve = []
    for t in np.linspace(0, 1, 51):
        m = (scores >= t) & ~hard
        curve.append({"threshold": round(float(t), 2), "automation_rate": float(m.mean()),
                      "auto_accuracy": float(correct[m].mean()) if m.any() else None})
    # Accuracy if the top-k% most confident claims are auto-coded (ranking quality, threshold-free).
    order = np.argsort(-np.where(hard, -1, scores))
    budget = []
    for pct in range(5, 101, 5):
        k = max(1, int(len(order) * pct / 100))
        budget.append({"automation_rate": pct / 100, "auto_accuracy": float(correct[order[:k]].mean())})

    by_spec = defaultdict(lambda: {"n": 0, "auto": 0, "auto_correct": 0, "correct": 0})
    for e, a_, ok in zip(encs, auto, correct):
        s = by_spec[e.specialty]
        s["n"] += 1
        s["auto"] += int(a_)
        s["auto_correct"] += int(a_ and ok)
        s["correct"] += int(ok)
    specialty = [{"specialty": k, "n": v["n"], "automation_rate": v["auto"] / v["n"],
                  "auto_accuracy": v["auto_correct"] / v["auto"] if v["auto"] else None,
                  "pipeline_accuracy": v["correct"] / v["n"]} for k, v in sorted(by_spec.items())]

    gold_codes = [set(e.codes) for e in encs]
    pred_codes = [set(a["rules"].codes) for a in assembled]
    per_code = []
    for c in code_labels:
        tp = sum(c in g and c in p for g, p in zip(gold_codes, pred_codes))
        fp = sum(c not in g and c in p for g, p in zip(gold_codes, pred_codes))
        fn = sum(c in g and c not in p for g, p in zip(gold_codes, pred_codes))
        if tp + fn:
            per_code.append({"code": c, "support": tp + fn, "precision": tp / (tp + fp) if tp + fp else 0.0,
                             "recall": tp / (tp + fn), "f1": 2 * tp / (2 * tp + fp + fn)})
    n_pred = sum(len(p) for p in pred_codes)
    n_gold = sum(len(g) for g in gold_codes)
    code_quality = {
        "unsupported_code_rate": sum(len(p - g) for p, g in zip(pred_codes, gold_codes)) / max(1, n_pred),
        "missed_code_rate": sum(len(g - p) for p, g in zip(pred_codes, gold_codes)) / max(1, n_gold),
        **evidence_coverage(pipe, encs[:200]),
    }
    return {
        "code_quality": code_quality,
        "claim_edits": edit_effect(encs, assembled, correct),
        "em_accuracy": float(np.mean([p == g for p, g in em_pairs])) if em_pairs else None,
        "pipeline_claim_accuracy": float(correct.mean()),
        "routing": {
            "target_precision": target_precision,
            "threshold": router.threshold,
            "router_model": router.name,
            "charge_cap": router.charge_cap,
            "family_calibration": router.family_calibration,
            "automation_rate": float(auto.mean()),
            "auto_accuracy": float(correct[auto].mean()) if auto.any() else None,
            "review_rate": float(1 - auto.mean()),
            "hard_flag_rate": float(hard.mean()),
            "errors_caught_by_review": float((~correct & ~auto).sum() / max(1, (~correct).sum())),
            # blueprint definitions: coverage = auto-processed / all eligible; selective risk = errors among auto-processed
            "coverage": float(auto.mean()),
            "selective_risk": float(1 - correct[auto].mean()) if auto.any() else None,
            "calibration": calibration(scores, correct),
            "stp": _stp.build(encs, assembled, scores, hard, correct, router.threshold),
            "curve": curve,
            "budget_curve": budget,
            "feature_importance": router.feature_importance(),
        },
        "by_specialty": specialty,
        "per_code": sorted(per_code, key=lambda r: -r["support"]),
    }


def evidence_coverage(pipe: CodingPipeline, encs: list[Encounter]) -> dict:
    """Share of model-derived codes that point at supporting text (rule-derived codes inherit theirs)."""
    with_ev = total = 0
    for e in encs:
        x = pipe.extract(e.text)
        rules, _ = pipe.guidelines(e.text, pipe.concepts_from(x["probs"]))
        derived = {a["action"].split(" ", 1)[1] for a in rules.audit if a["action"].startswith("added ")}
        for c in rules.codes:
            if c not in derived:
                total += 1
                with_ev += bool(x["evidence"].get(c))
    return {"evidence_coverage": with_ev / total if total else None, "evidence_sample": len(encs)}


def edit_effect(encs: list[Encounter], assembled: list[dict], correct: np.ndarray) -> dict:
    """How often pre-bill edits (core pack) would stop a claim, and whether the stopped claims were wrong."""
    from .edits import evaluate as edits
    deny_pred = np.array([not edits(a["rules"].codes, a["em"], e.text, "none", CODE_SET["effective_from"])["clean"]
                          for e, a in zip(encs, assembled)])
    deny_gold = np.array([not edits(e.codes, e.em, e.text, "none", CODE_SET["effective_from"])["clean"] for e in encs])
    return {
        "deny_rate_predicted": float(deny_pred.mean()),
        "deny_precision_predicted": float((~correct[deny_pred]).mean()) if deny_pred.any() else None,
        "deny_rate_gold": float(deny_gold.mean()),  # gold labels the edits reject (label noise, contradictory notes)
    }


def write_samples(test: list[Encounter], out: Path) -> None:
    samples = []
    rng = np.random.default_rng(3)
    for i in rng.choice(len(test), size=min(40, len(test)), replace=False):
        e = test[int(i)]
        samples.append({"id": e.id, "specialty": e.specialty, "text": e.text, "gold_codes": e.codes, "gold_em": e.em})
    (out / "samples.json").write_text(json.dumps(samples, indent=2))


def reevaluate(model_dir: Path, target_precision: float | None = None) -> dict:
    """Recompute the test-set sections of report.json for a saved model (no retraining)."""
    from .synth import load_jsonl
    rep_path = model_dir / "report.json"
    report = json.loads(rep_path.read_text())
    guard_path(model_dir / "data" / "test.jsonl")
    pipe = CodingPipeline.load(model_dir / "model")
    test = load_jsonl(model_dir / "data" / "test.jsonl")
    assembled = pipe.assemble_batch([e.text for e in test])
    synthetic = bool((report.get("dataset") or {}).get("synthetic", True))
    code_labels = sorted({c for e in test for c in e.codes} | set(ICD_CODES if synthetic else []))
    tp = target_precision or (report.get("routing") or {}).get("target_precision", 0.98)
    report.update(evaluate_claims(pipe, test, assembled, code_labels, tp, synthetic))
    rep_path.write_text(json.dumps(report, indent=2))
    return report


# --------------------------------------------------------------------------- atomic output
def extend_labels(concept_labels: list[str], code_labels: list[str],
                  feedback: list[Encounter]) -> tuple[list[str], list[str]]:
    """Add feedback labels that fall outside the base label spaces, so both model heads learn them."""
    fb_concepts = {c for e in feedback for c in e.concepts}
    fb_codes = {c for e in feedback for c in e.codes}
    return sorted(set(concept_labels) | fb_concepts), sorted(set(code_labels) | fb_codes)


@contextmanager
def staged_output(out: Path):
    """Build a model version in a hidden sibling dir and swap it into place only when complete.

    A failed or interrupted run leaves any existing version directory untouched, and a server
    reading the live model never sees a half-written one."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tag = f"{os.getpid()}-{uuid.uuid4().hex[:6]}"
    stage = out.parent / f".{out.name}.staging-{tag}"
    backup = out.parent / f".{out.name}.old-{tag}"
    stage.mkdir()
    try:
        yield stage
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
    if not out.exists():
        stage.rename(out)
        return
    out.rename(backup)
    try:
        stage.rename(out)
    except BaseException:
        backup.rename(out)
        shutil.rmtree(stage, ignore_errors=True)
        raise
    shutil.rmtree(backup, ignore_errors=True)


# --------------------------------------------------------------------------- main
def _train(args, out: Path) -> None:
    t0 = time.time()

    if args.data:
        encs, data_summary = load_dataset(args.data, seed=args.seed)
        if len(encs) < 60:
            raise SystemExit(f"Need at least 60 usable labeled encounters, got {len(encs)}: {data_summary}")
        concept_labels = sorted({c for e in encs for c in e.concepts})
        code_labels = sorted({c for e in encs for c in e.codes})
        source = str(args.data.name)
    else:
        encs = generate(args.n, seed=args.seed)
        data_summary = {"records": len(encs), "usable": len(encs)}
        concept_labels, code_labels, source = CONCEPT_LABELS, ICD_CODES, "synthetic"
    check_em = args.data is None or any(e.em for e in encs)
    print(f"data source: {source}  {data_summary}")
    n = len(encs)
    n_tr, n_dev = int(n * 2 / 3), int(n / 6)
    train, dev, test = encs[:n_tr], encs[n_tr : n_tr + n_dev], encs[n_tr + n_dev :]
    n_feedback = 0
    if args.feedback and args.feedback.exists():
        fb = load_feedback(args.feedback)
        train = train + fb
        n_feedback = len(fb)
        concept_labels, code_labels = extend_labels(concept_labels, code_labels, fb)
        print(f"added {n_feedback} coder-corrected encounters from {args.feedback}")
    guard_path(out / "data" / "test.jsonl")
    save_jsonl(test, out / "data" / "test.jsonl")
    save_jsonl(dev, out / "data" / "dev.jsonl")  # needed to recalibrate after RL fine-tuning
    print(f"data: train {len(train)}  dev {len(dev)}  test {len(test)}")

    # ---- optional JEPA self-supervised pretraining on all available notes (labels never used)
    cfg = TransformerConfig(epochs=args.epochs)
    unlabeled = load_unlabeled(args.unlabeled) if args.unlabeled else []
    vocab = Vocab.build([e.text for e in train] + unlabeled)
    pretrained, jepa_info = None, None
    if args.jepa_epochs > 0:
        texts = [e.text for e in train] + unlabeled
        print(f"JEPA pretraining on {len(texts)} notes ({len(unlabeled)} unlabeled extra)...")
        pretrained, losses = pretrain_jepa(texts, vocab, cfg, epochs=args.jepa_epochs)
        jepa_info = {"epochs": args.jepa_epochs, "notes": len(texts), "unlabeled_extra": len(unlabeled), "losses": losses}

    # ---- neural concept model + baselines
    print("training transformer (label-wise attention)...")
    tf = TransformerCoder.fit([e.text for e in train], [e.concepts for e in train], concept_labels,
                              cfg, vocab=vocab, pretrained=pretrained)
    print("training TF-IDF baselines...")
    base = TfidfCoder.fit([e.text for e in train], [e.concepts for e in train], concept_labels)
    e2e = TfidfCoder.fit([e.text for e in train], [e.codes for e in train], code_labels)

    # ---- AutoML 1: extractor blend + decision threshold, chosen on dev claim accuracy
    dev_texts = [e.text for e in dev]
    pt_dev, pb_dev = tf.predict_proba(dev_texts), base.predict_proba(dev_texts)
    print("AutoML: extractor blend and threshold...")
    blend = search_blend(pt_dev, pb_dev, concept_labels, dev_texts, [set(e.codes) for e in dev],
                         [set(e.concepts) for e in dev])
    thr = blend["threshold"]
    pipe = CodingPipeline(tf, base, None, thr, blend["blend"])

    # ---- AutoML 2: router model family + threshold
    print("AutoML: router model selection...")
    dev_a = pipe.assemble_batch(dev_texts, pt_dev, pb_dev)
    y_dev = np.array([claim_correct(e, a["rules"].codes, a["em"], check_em and e.em is not None or args.data is None)
                      for e, a in zip(dev, dev_a)], dtype=int)
    hard_dev = np.array([bool(a["rules"].flags) for a in dev_a])
    router, _ = Router.fit([a["features"] for a in dev_a], y_dev, hard_dev, args.target_precision)
    if args.charge_cap is not None:
        if args.charge_cap <= 0:
            raise SystemExit("--charge-cap must be positive")
        router.charge_cap = float(args.charge_cap)
    if args.qa_audits:
        cal = router.calibrate_from_qa(args.qa_audits, target_precision=args.target_precision,
                                       min_audits=args.qa_min_audits, min_auto=args.qa_min_auto)
        print(f"router family calibration from {args.qa_audits}: " +
              ", ".join(f"{f}={v['threshold']:.3f} ({v['status']})" for f, v in cal["families"].items()))
    pipe.router = router
    print(f"router {router.name}: threshold for >= {args.target_precision:.0%} auto-coded precision: {router.threshold:.3f}")
    pipe.automl = {"blend": blend, "router": {"selected": router.name, "leaderboard": router.leaderboard,
                                              "family_calibration": router.family_calibration,
                                              "charge_cap": router.charge_cap},
                   "jepa": jepa_info, "feedback_added": n_feedback}

    # ---- test evaluation
    test_texts = [e.text for e in test]
    gold_concepts = [set(e.concepts) for e in test]
    gold_codes = [set(e.codes) for e in test]
    pt = tf.predict_proba(test_texts)
    pb = base.predict_proba(test_texts)
    pe = e2e.predict_proba(test_texts)
    test_a = [pipe.assemble(t, pt[i], pb[i]) for i, t in enumerate(test_texts)]

    p_ens = pipe.combine(pt, pb)
    concept_metrics = {
        "transformer": prf(gold_concepts, sets_at(pt, concept_labels, best_threshold(pt_dev, concept_labels, [set(e.concepts) for e in dev]))),
        "tfidf_logreg": prf(gold_concepts, sets_at(pb, concept_labels, 0.5)),
        "automl_ensemble": prf(gold_concepts, sets_at(p_ens, concept_labels, thr)),
    }

    def with_rules(probs, t):
        return [set(apply_guidelines(s, **extract_facts(x)).codes) for s, x in zip(sets_at(probs, concept_labels, t), test_texts)]

    code_metrics = {
        "tfidf_end_to_end": prf(gold_codes, sets_at(pe, code_labels, 0.5)),
        "tfidf_plus_rules": prf(gold_codes, with_rules(pb, 0.5)),
        "transformer_plus_rules": prf(gold_codes, with_rules(pt, 0.5)),
        "automl_ensemble_plus_rules": prf(gold_codes, [set(a["rules"].codes) for a in test_a]),
    }
    ev = evaluate_claims(pipe, test, test_a, code_labels, args.target_precision, synthetic=args.data is None)
    report = {
        "dataset": {"source": source, "train": len(train), "dev": len(dev), "test": len(test),
                    "synthetic": args.data is None, "summary": data_summary,
                    "concept_labels": len(concept_labels), "icd_codes": len(code_labels)},
        "concept_extraction": concept_metrics,
        "claim_codes": code_metrics,
        **ev,
        "transformer_threshold": thr,
        "automl": pipe.automl,
        "train_seconds": round(time.time() - t0, 1),
    }
    pipe.save(out / "model")
    (out / "report.json").write_text(json.dumps(report, indent=2))

    write_samples(test, out)

    print(json.dumps({k: report[k] for k in ("concept_extraction", "claim_codes", "em_accuracy", "pipeline_claim_accuracy")}, indent=2))
    r = report["routing"]
    acc = f"{r['auto_accuracy']:.1%}" if r["auto_accuracy"] is not None else "n/a"
    print(f"automation {r['automation_rate']:.1%} at auto-coded accuracy {acc}; "
          f"errors caught by review {r['errors_caught_by_review']:.1%}")
    print(f"done in {report['train_seconds']}s -> {out}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="model version directory")
    ap.add_argument("--data", type=Path, default=None, help="labeled JSONL/JSON/CSV (see codingict/data.py); default: synthetic")
    ap.add_argument("--n", type=int, default=12000)
    ap.add_argument("--epochs", type=int, default=25)
    ap.add_argument("--target-precision", type=float, default=0.98)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--jepa-epochs", type=int, default=0,
                    help="self-supervised JEPA pretraining epochs before supervised training (0 = off)")
    ap.add_argument("--unlabeled", type=Path, default=None,
                    help="extra unlabeled notes for JEPA (JSONL/CSV with a 'text' field, or .txt with one note per blank-line block)")
    ap.add_argument("--feedback", type=Path, default=None,
                    help="coder corrections (artifacts/feedback.jsonl) to add to the training split")
    ap.add_argument("--qa-audits", type=Path, default=None,
                    help="QA audit records (JSONL/JSON) used to calibrate the auto-code threshold per code family")
    ap.add_argument("--qa-min-audits", type=int, default=10,
                    help="minimum QA audits for a code family before it may be auto-coded")
    ap.add_argument("--qa-min-auto", type=int, default=10,
                    help="minimum audited claims above a family's threshold to accept calibration")
    ap.add_argument("--charge-cap", type=float, default=None,
                    help="charge above which a claim is never auto-coded (default %s)" % DEFAULT_CHARGE_CAP)
    args = ap.parse_args()
    with staged_output(args.out) as out:
        _train(args, out)


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 2 and sys.argv[1] == "reevaluate":  # python -m codingict.train reevaluate <model dir>
        r = reevaluate(Path(sys.argv[2]))["routing"]
        print(json.dumps({k: r[k] for k in ("coverage", "selective_risk", "auto_accuracy")} |
                         {k: r["calibration"][k] for k in ("ece", "brier")}, indent=2))
    else:
        main()
