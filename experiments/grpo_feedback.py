"""Simulate coder feedback and run one GRPO learning cycle with the promotion gate.

    python experiments/grpo_feedback.py --base artifacts/models/synthetic-v1 --n 600

Coders review notes the model has never seen (a different generator seed); their final codes are the gold
codes. That file is exactly what the review queue writes to artifacts/feedback.jsonl. Then codingict.rl
fine-tunes, re-calibrates and decides whether the new version may replace the base.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ml"))
from codingict.synth import generate  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--base", type=Path, required=True)
ap.add_argument("--n", type=int, default=600)
ap.add_argument("--out", type=Path, default=Path("experiments/out/grpo"))
ap.add_argument("--epochs", type=int, default=3)
args = ap.parse_args()
args.out.mkdir(parents=True, exist_ok=True)
fb = args.out / "feedback.jsonl"
with fb.open("w") as f:
    for e in generate(args.n, seed=4242):
        f.write(json.dumps({"encounter_id": e.id, "specialty": e.specialty, "text": e.text,
                            "final_codes": e.codes, "final_em": e.em, "action": "edit"}) + "\n")
model_out = args.out / f"{args.base.name}-rl-demo"
subprocess.run([sys.executable, "-m", "codingict.rl", "--base", str(args.base.resolve()), "--feedback", str(fb.resolve()),
                "--out", str(model_out.resolve()), "--epochs", str(args.epochs)],
               cwd=Path(__file__).resolve().parents[1] / "ml", check=True)
rep = json.loads((model_out / "report.json").read_text())["automl"]["rl"]
print(json.dumps({"decision": rep["decision"], "comparison": rep["comparison"], "history": rep["history"]}, indent=2))
(args.out / "summary.json").write_text(json.dumps({"n_feedback": args.n, **{k: rep[k] for k in ("decision", "comparison", "history")}}, indent=2))
