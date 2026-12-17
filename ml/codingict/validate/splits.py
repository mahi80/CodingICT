"""Leakage-safe train/dev/test splits and a guard for frozen test files.

`split` groups encounters before assigning them, so one patient, site and time slice never lands on both sides
of a split. A patient that appears at more than one site is still kept together (the groups are merged through
the shared patient). `freeze` marks a test file as frozen; training code must call `guard_path` before reading
it, and a frozen file raises even if the path is reached indirectly.
"""
from __future__ import annotations

import hashlib
import os
import random
from dataclasses import dataclass
from pathlib import Path


class LeakageError(ValueError):
    """Raised when a proposed split puts the same patient on both sides."""


class FrozenSplitError(PermissionError):
    """Raised when training code tries to read a frozen test split."""


@dataclass
class Split:
    train: list
    dev: list
    test: list

    def __iter__(self):
        return iter((self.train, self.dev, self.test))


def _get(enc, name: str):
    if isinstance(enc, dict):
        return enc.get(name)
    return getattr(enc, name, None)


def _value(enc, name: str):
    """Read a split key with the common aliases used across encounter objects and records."""
    if name in ("patient", "patient_id"):
        v = _get(enc, name)
        if v in (None, ""):
            v = _get(enc, "patient_id") or _get(enc, "patient")
        return v
    if name in ("site", "site_id"):
        v = _get(enc, name)
        if v in (None, ""):
            v = _get(enc, "site") or _get(enc, "site_id")
        return v
    if name in ("time", "date", "service_date"):
        v = _get(enc, name)
        if v in (None, ""):
            v = _get(enc, "time") or _get(enc, "date") or _get(enc, "service_date")
        return v
    return _get(enc, name)


def _bucket(key: str, seed: int) -> float:
    return int(hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def _patient_of(enc, idx: int, by: tuple[str, ...]):
    if "patient" not in by and "patient_id" not in by:
        return None
    val = _value(enc, "patient_id")
    if val in (None, ""):
        return f"__enc_{idx}"
    return str(val)


def _patient_set(encs) -> set[str]:
    out = set()
    for i, e in enumerate(encs):
        val = _value(e, "patient_id")
        out.add(str(val) if val not in (None, "") else f"__enc_{id(e)}_{i}")
    return out


def check_no_patient_overlap(*groups) -> None:
    """Raise LeakageError if any patient appears in more than one of the given encounter groups."""
    seen: dict[str, int] = {}
    for gi, group in enumerate(groups):
        for p in _patient_set(group):
            if p in seen and seen[p] != gi:
                raise LeakageError(f"patient {p!r} appears in more than one split")
            seen[p] = gi


def leaks(train: list, test: list, keys: tuple[str, ...] = ("patient_id",)) -> dict[str, list]:
    """Values of each key found on both sides. Empty lists mean no leakage on that key."""
    out = {}
    for k in keys:
        a = {_value(r, k) for r in train if _value(r, k) not in (None, "")}
        b = {_value(r, k) for r in test if _value(r, k) not in (None, "")}
        out[k] = sorted(a & b, key=str)
    return out


def assert_no_leak(train: list, test: list, keys: tuple[str, ...] = ("patient_id",)) -> None:
    bad = {k: v for k, v in leaks(train, test, keys).items() if v}
    if bad:
        raise LeakageError(f"leakage between train and test: {({k: v[:5] for k, v in bad.items()})}")


def _group_key(enc, idx: int, by: tuple[str, ...]):
    parts = []
    for name in by:
        val = _value(enc, name)
        if val in (None, ""):
            if name in ("patient", "patient_id"):
                val = f"__enc_{idx}"
            else:
                raise ValueError(f"record {idx} has no '{name}'; cannot make a {name}-safe split")
        parts.append(str(val))
    return tuple(parts)


def _split_time_holdout(encs: list, by: tuple[str, ...], test_frac: float, dev_frac: float, seed: int) -> Split:
    if any(_value(r, "date") in (None, "") for r in encs):
        raise ValueError("time_holdout needs a date on every record")
    dates = sorted(_value(r, "date") for r in encs)
    cut = dates[int(len(dates) * (1 - test_frac))]
    late = {_group_key(r, i, by) for i, r in enumerate(encs) if str(_value(r, "date")) >= str(cut)}
    test = [r for i, r in enumerate(encs) if _group_key(r, i, by) in late]
    rest = [r for i, r in enumerate(encs) if _group_key(r, i, by) not in late]
    dev, train = [], []
    for i, r in enumerate(rest):
        g = _group_key(r, i, by)
        u = _bucket("|".join(g), seed)
        (dev if u < dev_frac / (1 - test_frac) else train).append(r)
    out = Split(train, dev, test)
    check_no_patient_overlap(out.train, out.dev, out.test)
    return out


def split(encs, by: tuple[str, ...] = ("patient", "site", "time"), dev_frac: float = 0.1,
          test_frac: float = 0.2, seed: int = 7, time_holdout: bool = False) -> Split:
    """Group-aware deterministic split. Groups sharing a patient are merged before assignment."""
    encs = list(encs)
    by = tuple(by)
    if not by:
        raise ValueError("by must name at least one dimension")
    if not 0 <= dev_frac < 1 or not 0 <= test_frac < 1 or dev_frac + test_frac >= 1:
        raise ValueError("dev_frac and test_frac must be non-negative and sum to less than 1")
    for k in by:
        missing = sum(_value(r, k) in (None, "") for r in encs)
        if missing:
            raise ValueError(f"{missing} record(s) have no '{k}'; cannot make a {k}-safe split")
    if not encs:
        return Split([], [], [])
    if time_holdout:
        return _split_time_holdout(encs, by, test_frac, dev_frac, seed)

    raw: dict[tuple, list] = {}
    group_patients: dict[tuple, set[str]] = {}
    patient_groups: dict[str, set[tuple]] = {}
    for i, e in enumerate(encs):
        key = _group_key(e, i, by)
        raw.setdefault(key, []).append(e)
        p = _patient_of(e, i, by)
        if p is not None:
            group_patients.setdefault(key, set()).add(p)
            patient_groups.setdefault(p, set()).add(key)

    # Merge groups that share a patient (union-find over composite group keys).
    parent: dict[tuple, tuple] = {k: k for k in raw}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for keys in patient_groups.values():
        keys = sorted(keys)
        for k in keys[1:]:
            union(keys[0], k)

    merged: dict[tuple, list] = {}
    for k, rows in raw.items():
        merged.setdefault(find(k), []).extend(rows)

    keys = sorted(merged)
    rng = random.Random(seed)
    rng.shuffle(keys)
    n = len(keys)
    if n == 0:
        return Split([], [], [])
    if n == 1:
        n_test = n_dev = 0
    elif n == 2:
        n_test, n_dev = (1 if test_frac > 0 else 0), 0
    else:
        n_test = max(1, int(round(n * test_frac))) if test_frac > 0 else 0
        n_dev = max(1, int(round(n * dev_frac))) if dev_frac > 0 else 0
        while n_test + n_dev >= n:
            if n_dev >= n_test and n_dev:
                n_dev -= 1
            elif n_test:
                n_test -= 1
            else:
                break
    test_keys, dev_keys, train_keys = keys[:n_test], keys[n_test:n_test + n_dev], keys[n_test + n_dev:]
    out = Split(
        [e for k in train_keys for e in merged[k]],
        [e for k in dev_keys for e in merged[k]],
        [e for k in test_keys for e in merged[k]],
    )
    check_no_patient_overlap(out.train, out.dev, out.test)
    return out


def _sidecar(path: Path) -> Path:
    return Path(path).with_name(Path(path).name + ".frozen")


def freeze(path: Path) -> Path:
    """Mark a test split file as frozen for training code."""
    p = Path(path)
    side = _sidecar(p)
    side.parent.mkdir(parents=True, exist_ok=True)
    side.write_text(str(p.resolve()), encoding="utf-8")
    return p


def is_frozen(path: Path) -> bool:
    p = Path(path).resolve()
    if _sidecar(p).exists():
        return True
    env = os.environ.get("CODINGICT_FROZEN_SPLITS", "")
    for item in env.split(os.pathsep):
        if item and Path(item).resolve() == p:
            return True
    return False


def guard_path(path: Path) -> Path:
    """Runtime guard: training code calls this before reading data; frozen files raise."""
    p = Path(path)
    if is_frozen(p):
        raise FrozenSplitError(f"{p} is a frozen test split and cannot be read by training code")
    return p
