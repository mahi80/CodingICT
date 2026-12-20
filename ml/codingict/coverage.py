"""Medical necessity under Medicare coverage policies: Local Coverage Determinations (LCD) and their billing and coding
articles, and National Coverage Determinations (NCD) that list covered diagnoses.

A policy names procedure codes and, for each group of them, the ICD-10-CM codes that support the service. A service
line for a listed procedure with none of its group's covered diagnoses is likely to be denied as not reasonable and
necessary, unless the patient signed an Advance Beneficiary Notice (ABN) and the line carries the GA modifier.

Nothing here downloads anything, and the tables are not in the repository: the CMS Medicare Coverage Database
publishes them under the AMA's CPT licence. Put each release under data/reference/coverage/<release>/ (or
$CODINGICT_REFDATA/coverage), either as CMS article files converted with scripts/import_mcd_articles.py, or written
by hand in the same simple form:

    policies.csv   policy_id, title, group, procedure, icd10, effective_from, effective_to
                   one row per (policy, group, procedure, covered diagnosis); `icd10` may end in "*" for every code
                   under a category ("E11.*"); dates are YYYY-MM-DD and may be empty
    manifest.json  optional: {"source": "...", "contractor": "...", "retrieved": "YYYY-MM-DD"}

Each release becomes one edit pack (`coverage-<release>`) for the payer "medicare":

    C01  a listed procedure with none of its group's covered diagnoses        review

It is a review, not a denial: some policies need two diagnoses together, some limit frequency or place, and LCDs
differ between Medicare contractors (MACs). This check knows only "at least one covered diagnosis", for every
contractor alike, unless the release says which contractor it is for.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .edits import ClaimCtx, Edit, Pack

_CODE = re.compile(r"^[A-Z0-9]{4,6}$")
_ICD = re.compile(r"^[A-Z][0-9][0-9A-Z](?:\.?[0-9A-Z]{0,4})?\*?$")
_RELEASE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,40}$")


def root() -> Path:
    base = os.environ.get("CODINGICT_REFDATA") or str(Path(__file__).resolve().parents[2] / "data" / "reference")
    return Path(base) / "coverage"


@dataclass(frozen=True)
class Rule:
    policy: str
    title: str
    group: str
    covered: tuple[str, ...]           # exact codes without dots, or a prefix ending in "*"
    start: str | None
    end: str | None

    def in_force(self, day: str) -> bool:
        return not ((self.start and day < self.start) or (self.end and day > self.end))

    def supports(self, dx: str) -> bool:
        d = dx.replace(".", "").upper()
        return any(d.startswith(c[:-1]) if c.endswith("*") else d == c for c in self.covered)


@dataclass(frozen=True)
class Release:
    name: str
    by_procedure: dict[str, tuple[Rule, ...]]
    manifest: dict


def _date(raw: str | None) -> str | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return dt.date.fromisoformat(raw[:10]).isoformat()
    except ValueError:
        return None


def parse(text: str) -> dict[str, tuple[Rule, ...]]:
    """policies.csv -> procedure -> rules (one per policy and group). Bad rows are left out."""
    groups: dict[tuple, dict] = {}
    for row in csv.DictReader(text.splitlines()):
        row = {str(k or "").strip().lower(): str(v or "").strip() for k, v in row.items()}
        proc, dx = row.get("procedure", "").upper(), row.get("icd10", "").upper().replace(".", "")
        if not _CODE.match(proc) or not _ICD.match(dx) or not row.get("policy_id"):
            continue
        key = (row["policy_id"], row.get("group") or "1", proc, _date(row.get("effective_from")), _date(row.get("effective_to")))
        g = groups.setdefault(key, {"title": row.get("title") or row["policy_id"], "covered": set()})
        g["covered"].add(dx)
    out: dict[str, list[Rule]] = {}
    for (policy, group, proc, start, end), g in groups.items():
        out.setdefault(proc, []).append(Rule(policy, g["title"], group, tuple(sorted(g["covered"])), start, end))
    return {p: tuple(sorted(rs, key=lambda r: (r.policy, r.group))) for p, rs in out.items()}


@lru_cache(maxsize=8)
def _load(folder: Path) -> Release | None:
    f = folder / "policies.csv"
    if not f.is_file():
        return None
    manifest = {}
    if (folder / "manifest.json").is_file():
        try:
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
    rules = parse(f.read_text(encoding="utf-8", errors="replace"))
    return Release(folder.name, rules, manifest) if rules else None


def releases(base: Path | None = None) -> list[Release]:
    base = base or root()
    if not base.is_dir():
        return []
    return [r for r in (_load(d) for d in sorted(base.iterdir()) if d.is_dir() and _RELEASE.match(d.name)) if r]


def gaps(release: Release, lines: list[tuple[str, list[str]]], day: str) -> list[dict]:
    """[(procedure, the diagnoses it points to)] -> the lines with no covered diagnosis under a policy in force."""
    out = []
    for proc, dxs in lines:
        for rule in release.by_procedure.get(proc.strip().upper(), ()):
            if rule.in_force(day) and not any(rule.supports(d) for d in dxs):
                out.append({"procedure": proc.upper(), "policy": rule.policy, "title": rule.title, "group": rule.group,
                            "diagnoses": list(dxs), "release": release.name})
    return out


def _check(release: Release):
    def check(c: ClaimCtx) -> list[str]:
        procs = [p for p in ([c.em] if c.em else []) + list(c.procedures) if p]
        found = gaps(release, [(p, list(c.codes)) for p in procs], c.dos.isoformat())
        return [f"{g['procedure']}: none of the diagnoses supports it under {g['policy']} ({g['title']}); "
                f"add a covered diagnosis the note supports, or get an ABN and add modifier GA" for g in found]
    return check


@lru_cache(maxsize=8)
def _pack(folder: Path) -> Pack | None:
    rel = _load(folder)
    if rel is None:
        return None
    src = rel.manifest.get("source") or "CMS Medicare Coverage Database (operator-supplied)"
    return Pack(f"coverage-{rel.name}", f"Medicare coverage policies {rel.name}",
                "Medical necessity: a listed procedure needs one of its covered diagnoses (LCD/NCD)",
                (Edit("C01", "No covered diagnosis for a listed procedure", "review", src, _check(rel)),),
                version_label=rel.name)


def packs(base: Path | None = None) -> list[Pack]:
    base = base or root()
    if not base.is_dir():
        return []
    return [p for p in (_pack(d) for d in sorted(base.iterdir()) if d.is_dir() and _RELEASE.match(d.name)) if p]


def status(base: Path | None = None) -> dict:
    return {"releases": [{"release": r.name, "procedures": len(r.by_procedure),
                          "policies": len({x.policy for rs in r.by_procedure.values() for x in rs}),
                          "source": r.manifest.get("source"), "contractor": r.manifest.get("contractor")}
                         for r in releases(base)]}


def clear_cache() -> None:
    _load.cache_clear()
    _pack.cache_clear()
