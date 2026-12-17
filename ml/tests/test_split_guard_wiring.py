"""Frozen test splits are refused by train.py, rl.py and selftrain.py before any fitting reads them."""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from codingict import rl, selftrain, train
from codingict.models.artifacts import UnsignedModelError
from codingict.validate import FrozenSplitError, freeze


def test_train_reevaluate_refuses_frozen_test_split(tmp_path):
    model_dir = tmp_path / "model-v1"
    (model_dir / "data").mkdir(parents=True)
    (model_dir / "report.json").write_text('{"dataset": {"synthetic": true}, "routing": {}}')
    freeze(model_dir / "data" / "test.jsonl")
    with pytest.raises(FrozenSplitError, match="frozen test split"):
        train.reevaluate(model_dir)


def test_train_train_refuses_before_writing_or_fitting_frozen_split(tmp_path):
    out = tmp_path / "trained"
    freeze(out / "data" / "test.jsonl")
    args = SimpleNamespace(data=None, n=60, seed=1, feedback=None, unlabeled=None)
    with pytest.raises(FrozenSplitError, match="frozen test split"):
        train._train(args, out)
    assert not (out / "data" / "test.jsonl").exists()  # stopped before save_jsonl/fitting


def test_rl_refuses_frozen_base_test_split(tmp_path, monkeypatch):
    base, out = tmp_path / "base", tmp_path / "out"
    freeze(base / "data" / "test.jsonl")
    monkeypatch.setattr(sys, "argv", ["rl.py", "--base", str(base), "--feedback",
                                      str(tmp_path / "feedback.jsonl"), "--out", str(out)])
    with pytest.raises(FrozenSplitError, match="frozen test split"):
        rl.main()
    assert not out.exists()


def test_selftrain_refuses_frozen_base_test_split(tmp_path, monkeypatch):
    base, out = tmp_path / "base", tmp_path / "out"
    freeze(base / "data" / "test.jsonl")
    monkeypatch.setattr(sys, "argv", ["selftrain.py", "--base", str(base), "--out", str(out)])
    with pytest.raises(FrozenSplitError, match="frozen test split"):
        selftrain.main()
    assert not out.exists()


def test_rl_and_selftrain_do_not_raise_guard_on_unfrozen_split(tmp_path, monkeypatch):
    base, out = tmp_path / "base", tmp_path / "out"
    (base / "data").mkdir(parents=True)
    (base / "data" / "test.jsonl").write_text("")
    monkeypatch.setattr(sys, "argv", ["rl.py", "--base", str(base), "--feedback",
                                      str(tmp_path / "feedback.jsonl"), "--out", str(out)])
    with pytest.raises(UnsignedModelError):
        rl.main()
    monkeypatch.setattr(sys, "argv", ["selftrain.py", "--base", str(base), "--out", str(out)])
    with pytest.raises(UnsignedModelError):
        selftrain.main()
