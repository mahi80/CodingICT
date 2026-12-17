"""Package 7 T5: signed model artifacts refuse unsigned or altered models."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from codingict.graph import Workspace
from codingict.models.artifacts import MANIFEST
from codingict.models import artifacts as art
from codingict.pipeline import CodingPipeline
from test_pipeline import pipe  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = ROOT / "artifacts" / "models" / "synthetic-v1" / "model"


def _tiny_signed(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "weights.bin").write_bytes(b"weights-v1")
    (path / "pipeline.json").write_text('{"threshold": 0.5}')
    art.sign_model(path, {"version": "tiny", "dataset_hash": "abc123", "seed": 7})
    return path


def test_T5_shipped_synthetic_model_is_signed_and_loads():
    manifest = art.verify_model(SHIPPED)
    assert manifest["key_id"] == "default" and manifest["algorithm"] == "hmac-sha256"
    assert {"pipeline.json", "tfidf.pkl", "transformer.pt", "router.pkl"} <= set(manifest["files"])
    assert manifest["lineage"]["version"] == "synthetic-v1"
    loaded = CodingPipeline.load(SHIPPED)
    assert loaded.artifact == manifest
    assert loaded.threshold == pytest.approx(json.loads((SHIPPED / "pipeline.json").read_text())["threshold"])


def test_T5_unsigned_model_refuses_to_load(tmp_path):
    empty = tmp_path / "unsigned"
    empty.mkdir()
    with pytest.raises(art.UnsignedModelError):
        art.verify_model(empty)
    with pytest.raises(art.UnsignedModelError):
        CodingPipeline.load(empty)
    ws = Workspace(tmp_path / "ws", default_model="unsigned")
    mdir = tmp_path / "ws" / "models" / "unsigned" / "model"
    mdir.mkdir(parents=True)
    (mdir / "pipeline.json").write_text('{"threshold": 0.5}')
    with pytest.raises(art.UnsignedModelError):
        ws.pipeline()


def test_T5_signed_save_carries_lineage_and_altered_model_refuses(pipe, tmp_path):  # noqa: F811
    p, _ = pipe
    out = tmp_path / "v2" / "model"
    p.save(out, lineage={"dataset_hash": "deadbeef", "seed": 11})
    loaded = CodingPipeline.load(out)
    assert loaded.artifact["lineage"]["version"] == "v2"
    assert loaded.artifact["lineage"]["dataset_hash"] == "deadbeef"
    assert loaded.artifact["lineage"]["seed"] == 11
    assert (out / MANIFEST).exists() and MANIFEST not in loaded.artifact["files"]

    meta = json.loads((out / "pipeline.json").read_text())
    meta["threshold"] = meta["threshold"] + 0.25
    (out / "pipeline.json").write_text(json.dumps(meta))
    with pytest.raises(art.ModelIntegrityError, match="altered"):
        CodingPipeline.load(out)
    ws = Workspace(tmp_path / "ws", default_model="test")
    shutil.copytree(out, tmp_path / "ws" / "models" / "test" / "model")
    with pytest.raises(art.ModelIntegrityError, match="altered"):
        ws.pipeline()


@pytest.mark.parametrize("tamper", ["bytes", "extra", "missing", "signature", "lineage", "json", "algorithm"])
def test_T5_any_tampering_refuses(tmp_path, tamper):
    d = _tiny_signed(tmp_path / tamper / "model")
    if tamper == "bytes":
        (d / "weights.bin").write_bytes(b"weights-v2")
    elif tamper == "extra":
        (d / "backdoor.bin").write_bytes(b"x")
    elif tamper == "missing":
        (d / "weights.bin").unlink()
    else:
        m = json.loads((d / MANIFEST).read_text())
        if tamper == "signature":
            m["signature"] = "0" * len(m["signature"])
        elif tamper == "lineage":
            m["lineage"]["dataset_hash"] = "poisoned"
        elif tamper == "json":
            (d / MANIFEST).write_text("{not json")
        else:
            m["algorithm"] = "none"
        if tamper != "json":
            (d / MANIFEST).write_text(json.dumps(m))
    with pytest.raises(art.ModelIntegrityError):
        art.verify_model(d)


def test_T5_env_key_signing_and_missing_or_wrong_key_refuses(tmp_path, monkeypatch):
    monkeypatch.delenv("CODINGICT_MODEL_SIGNING_KEY", raising=False)
    d = tmp_path / "envmodel"
    d.mkdir()
    (d / "w.bin").write_bytes(b"secret weights")
    monkeypatch.setenv("CODINGICT_MODEL_SIGNING_KEY", "signing-key-one")
    manifest = art.sign_model(d, {"version": "v1"})
    assert manifest["key_id"] == "env"
    assert art.verify_model(d)["key_id"] == "env"
    monkeypatch.setenv("CODINGICT_MODEL_SIGNING_KEY", "signing-key-two")
    with pytest.raises(art.ModelIntegrityError, match="signature"):
        art.verify_model(d)
    monkeypatch.delenv("CODINGICT_MODEL_SIGNING_KEY", raising=False)
    with pytest.raises(art.ModelIntegrityError, match="key is not set"):
        art.verify_model(d)
    monkeypatch.setenv("CODINGICT_MODEL_SIGNING_KEY", "signing-key-one")
    assert art.verify_model(SHIPPED)["key_id"] == "default"  # shipped default key still verified
