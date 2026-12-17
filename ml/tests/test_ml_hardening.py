"""Regression tests for ML-core code-review findings (live-model safety, validation, gates, labels)."""

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codingict import api
from codingict.train import staged_output


@pytest.fixture()
def api_env(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "JOBS", tmp_path / "jobs")
    monkeypatch.setattr(api, "DATASETS", tmp_path / "datasets")
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    api.ws.cache_clear()
    yield api, tmp_path
    api.ws.cache_clear()


def _fake_model(root: Path, name: str) -> Path:
    d = root / "models" / name
    (d / "model").mkdir(parents=True)
    (d / "model" / "pipeline.json").write_text("{}")
    (d / "report.json").write_text("{}")
    return d


# ---------------------------------------------------------------- finding: training can overwrite the live model
def test_training_refuses_existing_and_live_model_names(api_env, monkeypatch):
    a, root = api_env
    live = _fake_model(root, "synthetic-v1")
    (live / "report.json").write_text('{"pipeline_claim_accuracy": 0.9}')
    (root / "champion.json").write_text('{"model": "synthetic-v1"}')
    launched = []
    monkeypatch.setattr(a, "_launch", lambda cmd, name, extra: launched.append((cmd, name)) or {"id": "job-x"})
    c = TestClient(a.app)
    r = c.post("/train", json={"model_name": "synthetic-v1", "epochs": 1})
    assert r.status_code == 409
    assert launched == []
    assert not (root / "jobs").exists()
    assert (live / "report.json").read_text() == '{"pipeline_claim_accuracy": 0.9}'
    r = c.post("/train", json={"model_name": "synthetic-v2", "epochs": 1})
    assert r.status_code == 200 and launched[0][1] == "synthetic-v2"
    assert launched[0][0][launched[0][0].index("--out") + 1] == str(root / "models" / "synthetic-v2")


def test_training_refuses_duplicate_running_job(api_env, monkeypatch):
    a, root = api_env
    (root / "jobs").mkdir()
    (root / "jobs" / "job-abc.json").write_text('{"id": "job-abc", "model": "fresh", "started": 0, "pid": 1}')
    monkeypatch.setattr(a, "_job_state", lambda jid: {"status": "running"})
    r = TestClient(a.app).post("/train", json={"model_name": "fresh", "epochs": 1})
    assert r.status_code == 409 and "already running" in r.text


def test_launch_does_not_evict_cached_live_model(api_env, monkeypatch):
    a, _ = api_env

    class Proc:
        pid = 999999

    monkeypatch.setattr(a.subprocess, "Popen", lambda *args, **kwargs: Proc())
    ws = a.ws()
    sentinel = object()
    ws._pipes["live"] = sentinel
    a._launch([sys.executable, "-c", "pass"], "live", {})
    assert ws._pipes["live"] is sentinel


def test_staged_output_swaps_only_on_success(tmp_path):
    out = tmp_path / "v1"
    out.mkdir()
    (out / "old.txt").write_text("old")
    with staged_output(out) as stage:
        assert stage.parent == tmp_path and stage.name.startswith(".v1.staging-")
        (stage / "new.txt").write_text("new")
    assert (out / "new.txt").read_text() == "new"
    assert not (out / "old.txt").exists()
    assert [p.name for p in tmp_path.iterdir()] == ["v1"]


def test_staged_output_failure_leaves_live_version_untouched(tmp_path):
    out = tmp_path / "v1"
    out.mkdir()
    (out / "old.txt").write_text("old")
    with pytest.raises(RuntimeError):
        with staged_output(out) as stage:
            (stage / "new.txt").write_text("new")
            raise RuntimeError("training interrupted")
    assert (out / "old.txt").read_text() == "old"
    assert not (out / "new.txt").exists()
    assert [p.name for p in tmp_path.iterdir()] == ["v1"]


def test_staged_output_creates_new_version(tmp_path):
    with staged_output(tmp_path / "v2") as stage:
        (stage / "a.txt").write_text("a")
    assert (tmp_path / "v2" / "a.txt").read_text() == "a"
    assert [p.name for p in tmp_path.iterdir()] == ["v2"]


def test_workspace_models_ignores_hidden_staging_dirs(tmp_path):
    from codingict.graph import Workspace

    root = tmp_path / "art"
    _fake_model(root, "visible")
    _fake_model(root, ".visible.staging-1-abcdef")
    _fake_model(root, ".visible.old-1-abcdef")
    assert [m["name"] for m in Workspace(root, "visible").models()] == ["visible"]


def test_rl_refuses_to_overwrite_base_in_place(tmp_path):
    base = tmp_path / "models" / "v1"
    base.mkdir(parents=True)
    proc = subprocess.run([sys.executable, "-m", "codingict.rl", "--base", str(base),
                           "--feedback", str(tmp_path / "feedback.jsonl"), "--out", str(base)],
                          capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1])
    assert proc.returncode != 0
    assert "--out must differ from --base" in (proc.stdout + proc.stderr)
