"""Signed model artifacts.

Every saved model directory carries an ``artifact.json`` manifest: SHA-256 of every file in the
directory plus recorded lineage, signed with HMAC-SHA256. ``verify_model`` refuses an unsigned
directory, a missing or extra file, a changed byte or a bad signature before any weight is loaded.
The signing key comes from ``CODINGICT_MODEL_SIGNING_KEY``; shipped models are signed with the
built-in key (key_id "default") so production starts without extra configuration.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
from typing import Any

MANIFEST = "artifact.json"
ALGORITHM = "hmac-sha256"
_DEFAULT_KEY = b"codingict-model-artifact-signing-key-v1"


class ModelIntegrityError(ValueError):
    """The model directory is unsigned, altered, or its signature does not verify."""


class UnsignedModelError(ModelIntegrityError):
    """The model directory has no signature manifest."""


def _key(key_id: str) -> bytes:
    if key_id == "default":
        return _DEFAULT_KEY
    if key_id == "env":
        value = os.environ.get("CODINGICT_MODEL_SIGNING_KEY", "")
        if not value:
            raise ModelIntegrityError("model is signed with CODINGICT_MODEL_SIGNING_KEY but the key is not set")
        return value.encode("utf-8")
    raise ModelIntegrityError(f"unknown signing key id: {key_id!r}")


def _active_key() -> tuple[str, bytes]:
    value = os.environ.get("CODINGICT_MODEL_SIGNING_KEY", "")
    return ("env", value.encode("utf-8")) if value else ("default", _DEFAULT_KEY)


def _files(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in sorted(path.rglob("*")):
        if not p.is_file() or p.relative_to(path).as_posix() == MANIFEST:
            continue
        digest = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                digest.update(chunk)
        out[p.relative_to(path).as_posix()] = digest.hexdigest()
    return out


def _payload(body: dict[str, Any]) -> bytes:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _signature(body: dict[str, Any], key: bytes) -> str:
    return hmac.new(key, _payload(body), hashlib.sha256).hexdigest()


def sign_model(path: Path, lineage: dict[str, Any] | None = None) -> dict:
    """Sign every file in a model directory and write artifact.json."""
    path = Path(path)
    key_id, key = _active_key()
    body = {"format": 1, "algorithm": ALGORITHM, "key_id": key_id,
            "files": _files(path), "lineage": lineage or {}}
    manifest = {**body, "signature": _signature(body, key)}
    (path / MANIFEST).write_text(json.dumps(manifest, indent=2, sort_keys=True))
    return manifest


def verify_model(path: Path) -> dict:
    """Verify signature and file hashes; raises ModelIntegrityError (or UnsignedModelError)."""
    path = Path(path)
    manifest_path = path / MANIFEST
    if not manifest_path.is_file():
        raise UnsignedModelError(f"model at {path} is unsigned (missing {MANIFEST})")
    try:
        manifest = json.loads(manifest_path.read_text())
    except (OSError, json.JSONDecodeError) as e:
        raise ModelIntegrityError(f"unreadable model manifest at {manifest_path}: {e}") from e
    if not isinstance(manifest, dict):
        raise ModelIntegrityError("model manifest is not a JSON object")
    signature = manifest.get("signature")
    body = {k: v for k, v in manifest.items() if k != "signature"}
    if body.get("format") != 1 or body.get("algorithm") != ALGORITHM:
        raise ModelIntegrityError("unsupported model manifest format or algorithm")
    expected_files = body.get("files")
    if not isinstance(expected_files, dict) or not isinstance(body.get("lineage"), dict):
        raise ModelIntegrityError("model manifest is missing files or lineage")
    if not isinstance(signature, str) or not hmac.compare_digest(signature, _signature(body, _key(str(body.get("key_id"))))):
        raise ModelIntegrityError(f"model signature does not verify for {path}")
    actual_files = _files(path)
    missing = sorted(set(expected_files) - set(actual_files))
    extra = sorted(set(actual_files) - set(expected_files))
    if missing:
        raise ModelIntegrityError(f"model files missing: {missing}")
    if extra:
        raise ModelIntegrityError(f"unexpected model files: {extra}")
    altered = sorted(name for name, digest in expected_files.items() if actual_files.get(name) != digest)
    if altered:
        raise ModelIntegrityError(f"model files altered: {altered}")
    return manifest
