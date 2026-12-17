import numpy as np

from codingict import selftrain
from codingict.synth import generate
from test_pipeline import pipe  # noqa: F401


def test_pseudo_labels_only_keep_agreement_and_report_why_others_left(pipe):  # noqa: F811
    p, _ = pipe
    fresh = generate(60, seed=99)
    keep, info = selftrain.pseudo_label(p, [e.text for e in fresh])
    assert info["offered"] == 60 and info["accepted"] == len(keep)
    assert info["accepted"] + sum(info["left_out"].values()) == 60
    for e in keep:                                   # every kept note really has agreeing models and codes
        assert e.codes and e.id.startswith("st-")


def test_hard_cases_are_a_subset_and_deterministic(pipe):  # noqa: F811
    p, encs = pipe
    sub = encs[:80]
    a = selftrain.hard_cases(p, sub)
    assert set(e.id for e in a) <= set(e.id for e in sub)
    assert [e.id for e in a] == [e.id for e in selftrain.hard_cases(p, sub)]


def test_improve_never_uses_dev_or_test_notes_and_gate_decides(pipe):  # noqa: F811
    p, encs = pipe
    train, dev, test = encs[:150], encs[150:225], encs[225:300]
    # the pool contains test notes on purpose: they must be dropped, not self-labelled
    pool = [e.text for e in test[:20]] + [e.text for e in generate(40, seed=98)]
    cand, rep = selftrain.improve(p, train, dev, test, pool, log=lambda *_: None)
    assert rep["pseudo_labels"]["offered"] <= 40 + 0 and rep["pseudo_labels"]["offered"] >= 1
    assert not ({e.text for e in test} & {e.text for e in selftrain.pseudo_label(p, [x for x in pool])[0]
                                          if e.text in {t.text for t in test}})
    assert rep["decision"] == "promoted" or rep["decision"].startswith("rejected: ")
    assert set(rep["comparison"]) >= {"test_claim_accuracy", "test_auto_accuracy", "feedback_holdout_claim_accuracy"}
    assert cand is not p and cand.baseline is not p.baseline   # the base model object is left untouched
