"""Versioned policy store: draft -> review -> approved -> published -> superseded.

A published policy is immutable. Changes go through a new draft that names the version it supersedes; the
approver must be someone other than the author. Records live as JSON files under the store root.
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import re
from pathlib import Path

from .. import policy as calc


class PolicyError(ValueError):
    pass


class PolicyImmutableError(PolicyError):
    pass


class ApprovalError(PolicyError):
    pass


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _slug(version: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "-", str(version)).strip("-")
    if not s:
        raise PolicyError("version name is required")
    return s


class PolicyStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.dir = self.root / "policies"
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, version_id: str) -> Path:
        return self.dir / f"{_slug(version_id)}.json"

    def _read(self, version_id: str) -> dict:
        p = self._path(version_id)
        if not p.exists():
            raise PolicyError(f"unknown policy version {version_id!r}")
        return json.loads(p.read_text(encoding="utf-8"))

    def _write(self, rec: dict) -> None:
        p = self._path(rec["version"])
        if p.exists():
            old = json.loads(p.read_text(encoding="utf-8"))
            if old.get("status") == "published" and rec.get("status") != "superseded":
                immutable = {k: v for k, v in old.items() if k not in ("status", "superseded_by")}
                current = {k: v for k, v in rec.items() if k not in ("status", "superseded_by")}
                if immutable != current:
                    raise PolicyImmutableError(
                        f"policy {rec['version']} is published and immutable; create a new draft that supersedes it")
                return
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rec, indent=2), encoding="utf-8")
        tmp.replace(p)

    @staticmethod
    def _validate_policy(policy: dict) -> None:
        if not isinstance(policy, dict):
            raise PolicyError("policy must be an object")
        try:
            calc.calculate({"items": [], "tax": 0}, policy)
        except ValueError as e:
            raise PolicyError(f"invalid policy: {e}") from e

    def _all(self) -> list[dict]:
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.dir.glob("*.json"))
                if p.is_file()]

    def create_draft(self, policy: dict, author: str, version: str | None = None,
                     provenance: dict | None = None, supersedes: str | None = None) -> dict:
        if not author:
            raise PolicyError("author is required")
        self._validate_policy(policy)
        if version is None:
            n = 1
            existing = {r["version"] for r in self._all()}
            while f"v{n}" in existing:
                n += 1
            version = f"v{n}"
        if self._path(version).exists():
            raise PolicyError(f"policy version {version!r} already exists")
        if supersedes is not None:
            old = self.get(supersedes)
            if old["status"] not in ("published", "superseded"):
                raise PolicyError("only a published version can be superseded")
        now = _now()
        rec = {"version": version, "status": "draft", "author": author, "approver": None,
               "policy": copy.deepcopy(policy), "provenance": copy.deepcopy(provenance or {}),
               "supersedes": supersedes, "superseded_by": None, "created_at": now, "updated_at": now,
               "published_at": None}
        self._write(rec)
        return copy.deepcopy(rec)

    def get(self, version_id: str) -> dict:
        return copy.deepcopy(self._read(version_id))

    def list(self) -> list[dict]:
        return sorted((copy.deepcopy(r) for r in self._all()), key=lambda r: r["version"])

    def published(self) -> dict | None:
        rows = [r for r in self._all() if r.get("status") == "published"]
        return copy.deepcopy(sorted(rows, key=lambda r: r.get("published_at") or "")[-1]) if rows else None

    def update_draft(self, version_id: str, *, policy: dict | None = None, provenance: dict | None = None,
                     author: str | None = None) -> dict:
        rec = self._read(version_id)
        if rec["status"] != "draft":
            raise PolicyImmutableError(
                f"policy {version_id} is {rec['status']} and immutable; create a new draft that supersedes it")
        if author is not None:
            rec["author"] = author
        if policy is not None:
            self._validate_policy(policy)
            rec["policy"] = copy.deepcopy(policy)
        if provenance is not None:
            rec["provenance"] = copy.deepcopy(provenance)
        rec["updated_at"] = _now()
        self._write(rec)
        return copy.deepcopy(rec)

    def submit_review(self, version_id: str) -> dict:
        rec = self._read(version_id)
        if rec["status"] != "draft":
            raise PolicyError(f"policy {version_id} is {rec['status']}, not a draft")
        rec["status"] = "review"
        rec["updated_at"] = _now()
        self._write(rec)
        return copy.deepcopy(rec)

    def approve(self, version_id: str, approver: str) -> dict:
        rec = self._read(version_id)
        if rec["status"] != "review":
            raise PolicyError(f"policy {version_id} is {rec['status']}, not awaiting review")
        if not approver or approver == rec["author"]:
            raise ApprovalError("approver must be a different person from the author")
        rec["status"] = "approved"
        rec["approver"] = approver
        rec["updated_at"] = _now()
        self._write(rec)
        return copy.deepcopy(rec)

    def publish(self, version_id: str, approver: str | None = None) -> dict:
        rec = self._read(version_id)
        if rec["status"] != "approved":
            raise PolicyError(f"policy {version_id} is {rec['status']}, not approved")
        if approver is not None and approver == rec["author"]:
            raise ApprovalError("publisher must be a different person from the author")
        if rec.get("approver") in (None, "", rec["author"]):
            raise ApprovalError("approved version has no independent approver")
        now = _now()
        for other in self._all():
            if other["version"] != version_id and other.get("status") == "published":
                other["status"] = "superseded"
                other["superseded_by"] = version_id
                other["updated_at"] = now
                self._write(other)
        rec["status"] = "published"
        rec["published_at"] = now
        rec["updated_at"] = now
        self._write(rec)
        return copy.deepcopy(rec)

    def revise(self, published_id: str, policy: dict | None = None, author: str = "",
               version: str | None = None, provenance: dict | None = None) -> dict:
        """Create a new draft superseding a published version (the only way to change a published policy)."""
        old = self.get(published_id)
        if old["status"] not in ("published", "superseded"):
            raise PolicyError("only a published version can be revised")
        if not author:
            raise PolicyError("author is required")
        return self.create_draft(policy if policy is not None else old["policy"], author, version=version,
                                 provenance=provenance if provenance is not None else old.get("provenance"),
                                 supersedes=published_id)
