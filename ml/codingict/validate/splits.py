"""Leakage-safe splits. Random splits leak when one patient's copied-forward notes land on both sides, so a split here
keeps each patient (and optionally each site) on one side, and can hold out the most recent dates as the test set.

Records are dicts (or objects) with optional keys: patient_id, site, date (YYYY-MM-DD). A split that cannot honour a
requested key because the key is missing raises instead of quietly falling back to a random split.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict


def _get(r, k):
    return r.get(k) if isinstance(r, dict) else getattr(r, k, None)


def _bucket(key: str, seed: int) -> float:
    return int(hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def split(records: list, by: tuple[str, ...] = ("patient_id",), test_frac: float = 0.2, dev_frac: float = 0.1,
          time_holdout: bool = False, seed: int = 7) -> tuple[list, list, list]:
    """Return (train, dev, test). Grouping keys in `by` keep groups whole. With time_holdout, test is the latest dates."""
    for k in by:
        missing = sum(_get(r, k) in (None, "") for r in records)
        if missing:
            raise ValueError(f"{missing} record(s) have no '{k}'; cannot make a {k}-safe split")
    if time_holdout:
        if any(not _get(r, "date") for r in records):
            raise ValueError("time_holdout needs a date on every record")
        dates = sorted(_get(r, "date") for r in records)
        cut = dates[int(len(dates) * (1 - test_frac))]
        # whole groups go to test if any of their records fall on or after the cut, so no group straddles the line
        late = {tuple(_get(r, k) for k in by) for r in records if _get(r, "date") >= cut}
        test = [r for r in records if tuple(_get(r, k) for k in by) in late]
        rest = [r for r in records if tuple(_get(r, k) for k in by) not in late]
        dev = [r for r in rest if _bucket("|".join(map(str, (_get(r, k) for k in by))), seed) < dev_frac / (1 - test_frac)]
        train = [r for r in rest if r not in dev]
        return train, dev, test
    groups: dict[tuple, list] = defaultdict(list)
    for r in records:
        groups[tuple(_get(r, k) for k in by)].append(r)
    train, dev, test = [], [], []
    for g, rs in groups.items():
        u = _bucket("|".join(map(str, g)), seed)
        (test if u < test_frac else dev if u < test_frac + dev_frac else train).extend(rs)
    return train, dev, test


def leaks(train: list, test: list, keys: tuple[str, ...] = ("patient_id",)) -> dict[str, list]:
    """Values of each key found on both sides. Empty lists mean no leakage on that key."""
    out = {}
    for k in keys:
        a = {_get(r, k) for r in train if _get(r, k) not in (None, "")}
        b = {_get(r, k) for r in test if _get(r, k) not in (None, "")}
        out[k] = sorted(a & b, key=str)
    return out


def assert_no_leak(train: list, test: list, keys: tuple[str, ...] = ("patient_id",)) -> None:
    bad = {k: v for k, v in leaks(train, test, keys).items() if v}
    if bad:
        raise ValueError(f"leakage between train and test: {({k: v[:5] for k, v in bad.items()})}")
