"""End-to-end coding pipeline: neural concepts -> guideline rules -> E/M -> routing.

The concept probabilities the rules act on blend two models,
    p = blend * transformer + (1 - blend) * tfidf
where `blend` and the decision `threshold` are picked automatically on the dev
split (see automl.py). Each step is a plain method, so it can run inline for
batch evaluation or as a LangGraph node (flow.py).
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np

from .codes import EM_LEVELS, ICD10, MDM_ORDER, title
from .mdm import assign_em
from .models.baseline import TfidfCoder
from .models.transformer import TransformerCoder
from .router import DEFAULT_CHARGE_CAP, Router, code_family
from .rules import RulesResult, apply_guidelines, extract_facts
from .safety import assertions, injection_signals, provenance, validate
from .synth import SPECIALTIES, STATUS_CONCEPTS

SPECIALTY_INDEX = {s: i for i, s in enumerate(SPECIALTIES)}


def specialty_of(text: str) -> str:
    m = re.search(r"^SPECIALTY:\s*(.+)$", text, re.M)
    return m.group(1).strip() if m else "Unknown"


def _entropy(p: np.ndarray) -> float:
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return float(-(p * np.log(p) + (1 - p) * np.log(1 - p)).sum())


class CodingPipeline:
    def __init__(self, transformer: TransformerCoder, baseline: TfidfCoder,
                 router: Router | None = None, threshold: float = 0.5, blend: float = 1.0,
                 automl: dict | None = None):
        self.transformer = transformer
        self.baseline = baseline
        self.router = router
        self.threshold = threshold
        self.blend = blend
        self.automl = automl or {}
        self.version: str | None = None  # model version name, set by whoever loads it
        self.labels = transformer.labels

    # ---------------------------------------------------------------- steps
    def combine(self, pt: np.ndarray, pb: np.ndarray) -> np.ndarray:
        return self.blend * pt + (1.0 - self.blend) * pb

    def extract(self, text: str) -> dict:
        """Neural step: transformer probs + attention evidence, TF-IDF probs, blended probs."""
        pt, evidence = self.transformer.explain(text)
        pb = self.baseline.predict_proba([text])[0]
        return {"transformer": pt, "baseline": pb, "probs": self.combine(pt, pb), "evidence": evidence}

    def concepts_from(self, p: np.ndarray, threshold: float | None = None) -> list[str]:
        thr = self.threshold if threshold is None else threshold
        return [l for l, x in zip(self.labels, p) if x >= thr]

    @staticmethod
    def guidelines(text: str, concepts: list[str], enabled: set[str] | None = None) -> tuple[RulesResult, dict]:
        facts = extract_facts(text)
        return apply_guidelines(concepts, **facts, enabled=enabled), facts

    @staticmethod
    def level_em(text: str) -> tuple[str | None, dict]:
        return assign_em(text)

    def disagreement(self, pt: np.ndarray | None, pb: np.ndarray | None) -> list[str]:
        """Concepts the two extractors disagree on (each at its natural 0.5 cut)."""
        if pt is None or pb is None:
            return []
        a = {l for l, x in zip(self.labels, pt) if x >= 0.5}
        b = {l for l, x in zip(self.labels, pb) if x >= 0.5}
        return sorted(a ^ b)

    def features(self, text: str, p: np.ndarray, concepts: list[str], rules: RulesResult, em: str | None,
                 mdm: dict, pt: np.ndarray | None = None, pb: np.ndarray | None = None) -> dict:
        thr = self.threshold
        dx_concepts = [c for c in concepts if c not in STATUS_CONCEPTS]
        pred_p = [x for x in p if x >= thr]
        neg_p = [x for x in p if x < thr]
        return {
            "min_margin": float(np.min(np.abs(p - thr))),
            "n_uncertain": int(((p > 0.1) & (p < 0.9)).sum()),
            "min_pred_prob": float(min(pred_p)) if pred_p else 1.0,
            "max_neg_prob": float(max(neg_p)) if neg_p else 0.0,
            "sum_entropy": _entropy(p),
            "n_concepts": len(concepts),
            "n_codes": len(rules.codes),
            "n_flags": len(rules.flags),
            "n_disagree": len(self.disagreement(pt, pb)),
            "oov_rate": self.transformer.vocab.oov_rate(text),
            "n_tokens": len(text.split()),
            "mdm_problem_gap": abs(len(mdm["detail"]["problems_addressed"]) - len(dx_concepts)),
            "preventive": int(em is None),
            "specialty": SPECIALTY_INDEX.get(specialty_of(text), len(SPECIALTY_INDEX)),
            "em_rank": MDM_ORDER.index(mdm["level"]),
        }

    def route(self, p: np.ndarray, rules: RulesResult, feats: dict, pt: np.ndarray | None = None,
              pb: np.ndarray | None = None, threshold: float | None = None, text: str | None = None,
              charge: float | None = None, charge_cap: float | None = None,
              llm: dict | None = None, require_llm: bool = False) -> dict:
        """Router decision plus the discrepancies that explain it.

        When the router was calibrated from QA audits, every proposed code family must clear
        its own calibrated threshold (uncalibrated families never auto-code). A charge above
        the cap, or a missing/disagreeing LLM second opinion when required, also sends the
        claim to a human.
        """
        reasons = list(rules.flags)
        score = None
        bar = threshold if threshold is not None else (self.router.threshold if self.router else None)
        family_bars: dict[str, float] = {}
        if self.router is not None:
            score = float(self.router.score([feats])[0])
            if score < bar:
                reasons.append(f"Router ({self.router.name}) P(correct) {score:.2f} below auto-code bar {bar:.2f}")
            if self.router.calibration_active():
                families = sorted({code_family(c) for c in rules.codes})
                if not families:
                    bar = max(bar, 1.01)
                    reasons.append("No code family with a calibrated auto-coding threshold")
                for fam in families:
                    calibrated = fam in self.router.family_thresholds
                    fthr = self.router.family_threshold(fam)
                    family_bars[fam] = fthr
                    bar = max(bar, fthr)
                    if score < fthr:
                        if calibrated:
                            reasons.append(f"Router ({self.router.name}) score {score:.2f} below calibrated bar "
                                           f"{fthr:.2f} for code family {fam}")
                        else:
                            reasons.append(f"Code family {fam} has no QA calibration; auto-coding disabled for it")
        cap = charge_cap if charge_cap is not None else (
            self.router.charge_cap if self.router is not None else DEFAULT_CHARGE_CAP)
        charge_ok = True
        if charge is not None:
            try:
                amount = float(charge)
            except (TypeError, ValueError):
                amount = float("nan")
            if not math.isfinite(amount) or amount < 0:
                charge_ok = False
                reasons.append(f"Invalid charge amount {charge!r}; auto-coding requires a finite non-negative charge")
            elif amount > cap:
                charge_ok = False
                reasons.append(f"Charge {amount:,.2f} above auto-coding cap {cap:,.2f}")
        llm_ok = True
        if require_llm:
            if llm is None:
                llm_ok = False
                reasons.append("LLM second opinion required before auto-coding (not run)")
            elif llm.get("error") or llm.get("agree") is not True:
                llm_ok = False
                detail = llm.get("error") or llm.get("rationale") or "did not agree"
                reasons.append(f"LLM second opinion did not agree: {str(detail)[:200]}")
        # Codes whose probability sits close to the cut, the closest first. The band is at most half the threshold:
        # a fixed 0.3 around a threshold of 0.25 reached down to zero, and the line then named nearly every code.
        band = min(0.3, self.threshold / 2)
        near = sorted((abs(float(x) - self.threshold), l) for l, x in zip(self.labels, p) if abs(float(x) - self.threshold) < band)
        if near:
            reasons.append("Borderline confidence for: " + ", ".join(l for _, l in near))
        diff = self.disagreement(pt, pb)
        if diff:
            reasons.append("Transformer and TF-IDF disagree on: " + ", ".join(diff))
        if feats["oov_rate"] > 0.03:
            reasons.append(f"Unusual vocabulary / possible typos ({feats['oov_rate']:.1%} unknown tokens)")
        ood = feats.get("oov_rate", 0) > 0.10  # hard out-of-distribution stop (see safety.validate)
        if ood:
            reasons.append(f"Out of distribution: {feats['oov_rate']:.0%} unknown words")
        injected = injection_signals(text) if text else []
        if injected:
            ood = True
            reasons.append("Note contains instructions aimed at an automated system: " + "; ".join(injected))
        auto = (not rules.flags and not ood and charge_ok and llm_ok
                and score is not None and score >= bar)
        out = {"decision": "auto" if auto else "review", "router_score": score, "router_threshold": bar,
               "router_model": self.router.name if self.router else None,
               "reasons": [] if auto else reasons, "watch": reasons if auto else []}
        if family_bars:
            out["family_thresholds"] = family_bars
        if charge is not None:
            out["charge"] = charge
        out["charge_cap"] = cap
        if require_llm:
            out["llm_required"] = True
        return out

    def assemble(self, text: str, pt: np.ndarray, pb: np.ndarray) -> dict:
        """All symbolic steps for one note (batch training / evaluation path)."""
        p = self.combine(pt, pb)
        concepts = self.concepts_from(p)
        rules, facts = self.guidelines(text, concepts)
        em, mdm = self.level_em(text)
        feats = self.features(text, p, concepts, rules, em, mdm, pt, pb)
        return {"concepts": concepts, "rules": rules, "facts": facts, "em": em, "mdm": mdm, "features": feats}

    def assemble_batch(self, texts: list[str], pt: np.ndarray | None = None, pb: np.ndarray | None = None) -> list[dict]:
        pt = self.transformer.predict_proba(texts) if pt is None else pt
        pb = self.baseline.predict_proba(texts) if pb is None else pb
        return [self.assemble(t, pt[i], pb[i]) for i, t in enumerate(texts)]

    def present(self, text: str, p: np.ndarray, evidence: dict, concepts: list[str], rules: RulesResult,
                facts: dict, em: str | None, mdm: dict, feats: dict, routing: dict) -> dict:
        """API-shaped result: codes with confidence, evidence and provenance."""
        prob = dict(zip(self.labels, (float(x) for x in p)))
        codes = []
        for c in rules.codes:
            derived_by = [e for e in rules.audit if e["action"] == f"added {c}"]
            if derived_by:  # rule-derived codes inherit evidence from their source concepts
                ev = [evidence[s][0] for s in concepts if s not in rules.codes and evidence.get(s)][:3]
            else:
                ev = evidence.get(c, [])[:2]
            codes.append({
                "code": c, "title": title(c),
                "category": ICD10[c].category if c in ICD10 else "",
                "confidence": prob.get(c) if not derived_by else None,
                "source": "rule" if derived_by else "model",
                "rule": derived_by[0]["rule"] if derived_by else None,
                "evidence": ev,
            })
        em_title = EM_LEVELS[em] if em else "Preventive visit - office E/M not assigned"
        model_ev = {c["code"]: c["evidence"] for c in codes if c["source"] == "model"}
        asserted = assertions(text, model_ev, list(model_ev))
        findings = validate(rules.codes, rules.flags, asserted, feats.get("oov_rate"), specialty_of(text),
                            set(SPECIALTY_INDEX), text)
        return {
            **routing,
            "codes": codes,
            "em": {"code": em, "title": em_title,
                   "mdm": {k: mdm[k] for k in ("problems", "data", "risk", "level")},
                   "detail": mdm["detail"]},
            "concepts": [{"code": c, "title": title(c), "confidence": prob.get(c, 0.0)} for c in concepts],
            "candidates": sorted(({"code": l, "title": title(l), "confidence": x} for l, x in prob.items() if x >= 0.05),
                                 key=lambda x: -x["confidence"]),
            "audit": rules.audit,
            "facts": facts,
            "specialty": specialty_of(text),
            "features": feats,
            "assertions": asserted,
            "validation": findings,
            "provenance": provenance(self.version),
        }

    def code(self, text: str) -> dict:
        """Run every step inline (no workflow state). The API runs flows instead."""
        x = self.extract(text)
        concepts = self.concepts_from(x["probs"])
        rules, facts = self.guidelines(text, concepts)
        em, mdm = self.level_em(text)
        feats = self.features(text, x["probs"], concepts, rules, em, mdm, x["transformer"], x["baseline"])
        routing = self.route(x["probs"], rules, feats, x["transformer"], x["baseline"], text=text)
        return self.present(text, x["probs"], x["evidence"], concepts, rules, facts, em, mdm, feats, routing)

    # ---------------------------------------------------------------- persistence
    def save(self, path: Path, lineage: dict | None = None) -> None:
        from .models.artifacts import sign_model
        path.mkdir(parents=True, exist_ok=True)
        self.transformer.save(path)
        self.baseline.save(path)
        if self.router:
            self.router.save(path)
        (path / "pipeline.json").write_text(json.dumps(
            {"threshold": self.threshold, "blend": self.blend, "automl": self.automl}))
        sign_model(path, {"version": path.parent.name if path.name == "model" else path.name,
                          "threshold": self.threshold, "blend": self.blend, "automl": self.automl,
                          **(lineage or {})})

    @classmethod
    def load(cls, path: Path) -> "CodingPipeline":
        from .models.artifacts import verify_model
        path = Path(path)
        manifest = verify_model(path)
        meta = json.loads((path / "pipeline.json").read_text())
        router = Router.load(path) if Router.exists(path) else None
        pipe = cls(TransformerCoder.load(path), TfidfCoder.load(path), router, meta["threshold"],
                   meta.get("blend", 1.0), meta.get("automl"))
        pipe.version = path.parent.name if path.name == "model" else path.name
        pipe.artifact = manifest
        return pipe
