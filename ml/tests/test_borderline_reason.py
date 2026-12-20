"""The review reason that names the codes whose probability sits close to the cut.

Until 20 Dec 2026 the band was a fixed 0.3 either side of the decision threshold. The threshold picked on the
development set is 0.25, so the band reached down to zero and the line named nearly every code the model knows (285
of 287 on a typical note; 2,163 characters on a note sent to the live site that day).
"""
from __future__ import annotations

import numpy as np
import pytest
from codingict.pipeline import CodingPipeline
from codingict.rules import RulesResult

LABELS = ["E11.9", "I10", "J45.909", "K21.9", "M54.50", "R05.9"]


def reasons(threshold: float, probs: list[float]) -> list[str]:
    p = object.__new__(CodingPipeline)
    p.labels, p.threshold, p.router = list(LABELS), threshold, None
    out = p.route(np.array(probs), RulesResult(codes=["E11.9"], audit=[], flags=[]), {"oov_rate": 0.0}, text="note")
    return [r for r in out["reasons"] if r.startswith("Borderline")]


def test_only_codes_near_the_cut_are_named_the_closest_first():
    #                       picked   just over  just under  nowhere near ...
    got = reasons(0.25, [0.90,    0.30,      0.21,       0.01,  0.00,  0.05])
    assert got == ["Borderline confidence for: J45.909, I10"]           # 0.04 from the cut, then 0.05


def test_a_code_the_model_gives_next_to_nothing_is_never_borderline():
    assert reasons(0.25, [0.90, 0.80, 0.02, 0.01, 0.00, 0.03]) == []
    assert reasons(0.25, [0.90, 0.12, 0.38, 0.00, 0.00, 0.00]) == []    # the band is half the threshold: 0.125 to 0.375
    assert reasons(0.25, [0.90, 0.13, 0.37, 0.00, 0.00, 0.00]) == ["Borderline confidence for: I10, J45.909"]


@pytest.mark.parametrize("threshold, low, high", [(0.5, 0.26, 0.74), (0.7, 0.41, 0.99), (0.9, 0.61, 0.99)])
def test_the_band_is_never_wider_than_it_was(threshold, low, high):
    """Half the threshold, and 0.3 at most: for a threshold of 0.6 and above nothing has changed."""
    inside = reasons(threshold, [low, high, 0.0, 0.0, 0.0, 0.0])
    assert inside and set(inside[0].split(": ")[1].split(", ")) == {"E11.9", "I10"}
    edge = max(0.0, threshold - min(0.3, threshold / 2) - 0.01)
    assert reasons(threshold, [edge, 0.0, 0.0, 0.0, 0.0, 0.0]) == []


def test_the_line_does_not_decide_anything():
    p = object.__new__(CodingPipeline)
    p.labels, p.threshold, p.router = list(LABELS), 0.25, None
    rules = RulesResult(codes=["E11.9"], audit=[], flags=[])
    near = p.route(np.array([0.9, 0.26, 0.24, 0, 0, 0]), rules, {"oov_rate": 0.0}, text="note")
    far = p.route(np.array([0.9, 0.9, 0.0, 0, 0, 0]), rules, {"oov_rate": 0.0}, text="note")
    assert near["decision"] == far["decision"]
