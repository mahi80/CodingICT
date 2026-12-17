"""End-to-end smoke test on a tiny model (seconds on CPU)."""

import numpy as np
import pytest

from codingict.models.baseline import TfidfCoder
from codingict.models.transformer import TransformerCoder, TransformerConfig
from codingict.pipeline import CodingPipeline
from codingict.router import Router
from codingict.synth import CONCEPT_LABELS, generate


@pytest.fixture(scope="module")
def pipe(tmp_path_factory):
    encs = generate(300, seed=3)
    texts, labels = [e.text for e in encs], [e.concepts for e in encs]
    tf = TransformerCoder.fit(texts, labels, CONCEPT_LABELS, TransformerConfig(epochs=1, d_model=32, att_dim=32, d_ff=64), log=lambda *_: None)
    base = TfidfCoder.fit(texts, labels, CONCEPT_LABELS)
    p = CodingPipeline(tf, base, None, 0.5)
    a = p.assemble_batch(texts[:200])
    y = np.array([i % 2 for i in range(200)])
    p.router, _ = Router.fit([x["features"] for x in a], y, np.zeros(200, dtype=bool))
    path = tmp_path_factory.mktemp("model")
    p.save(path)
    return CodingPipeline.load(path), encs


def test_code_output_shape(pipe):
    p, encs = pipe
    r = p.code(encs[0].text)
    assert r["decision"] in {"auto", "review"}
    assert {"codes", "em", "audit", "reasons", "candidates"} <= set(r)
    for c in r["codes"]:
        assert c["source"] in {"model", "rule"}
        for ev in c["evidence"]:
            assert encs[0].text[ev["start"]:ev["end"]] == ev["text"]


def test_hard_flags_force_review(pipe):
    p, _ = pipe
    note = ("VISIT TYPE: Established patient office visit\nSPECIALTY: Orthopedics\n"
            "ASSESSMENT AND PLAN:\n1. Knee osteoarthritis - stable. Continue meloxicam.")
    r = p.code(note)
    if any(c["code"] == "M17.10" for c in r["codes"]):
        assert r["decision"] == "review"


def _workspace(p, tmp_path):
    from codingict.graph import Workspace

    p.save(tmp_path / "models" / "test" / "model")
    return Workspace(tmp_path, default_model="test")


def test_default_flows_are_valid(pipe, tmp_path):
    p, _ = pipe
    ws = _workspace(p, tmp_path)
    flows = ws.flows()
    assert {f["id"] for f in flows} == {"autonomous-coding", "behavioral-health-review", "cognitive-coding", "pilot-shadow"}
    assert all(f["valid"] for f in flows)


def test_langgraph_flow_pauses_and_resumes(pipe, tmp_path):
    from codingict.graph import Workspace

    p, encs = pipe
    ws = _workspace(p, tmp_path)
    flow = ws.get_flow("autonomous-coding")
    next(n for n in flow["nodes"] if n["type"] == "route.automl")["config"]["threshold"] = 1.01  # force review
    ws.save_flow(flow)

    out = ws.submit(encs[1].text, "autonomous-coding", "enc-test")
    assert out["status"] == "pending_review"
    assert out["waiting_on"] == ["review"]
    assert [t["node"] for t in out["trace"]] == ["note", "tf", "tfidf", "ens", "rules", "em", "router"]
    assert out["trace"][-1]["port"] == "review"
    assert ws.encounters("pending_review")[0]["encounter_id"] == "enc-test"

    done = ws.review("enc-test", "edit", codes=["I10"], em="99213", note="test", reason="model_error")
    assert done["status"] == "finalized"
    assert done["claim"]["source"] == "coder"
    assert [c["code"] for c in done["claim"]["icd10"]] == ["I10"]
    assert ws.feedback_path.read_text().count("\n") == 1

    # Restart: a new workspace over the same SQLite file still sees the finished thread.
    ws2 = Workspace(tmp_path, default_model="test")
    assert ws2.view("enc-test")["status"] == "finalized"


def test_specialty_gate_flow(pipe, tmp_path):
    p, _ = pipe
    ws = _workspace(p, tmp_path)
    note = ("VISIT TYPE: Established patient office visit\nSPECIALTY: Behavioral health\n"
            "ASSESSMENT AND PLAN:\n1. Generalized anxiety disorder - stable. Continue buspirone.")
    out = ws.submit(note, "behavioral-health-review")
    assert out["status"] == "pending_review"
    assert out["pending"]["queue"] == "behavioral-health"


def test_validation_catches_broken_flows():
    from codingict.flow import validate_flow

    flow = {"nodes": [{"id": "a", "type": "input.note"}, {"id": "r", "type": "rules.icd10"},
                      {"id": "c", "type": "output.claim"}],
            "edges": [{"source": "a", "target": "r"}, {"source": "r", "target": "c"}]}
    msgs = [e["message"] for e in validate_flow(flow)]
    assert any("needs concepts" in m for m in msgs)

    flow["nodes"].append({"id": "x", "type": "route.automl"})
    msgs = [e["message"] for e in validate_flow(flow)]
    assert any("not reachable" in m for m in msgs)
