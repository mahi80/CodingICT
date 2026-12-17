"""Cube definitions: who owns each knowledge source, how authoritative it is, and its effective dates."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Cube:
    name: str
    owner: str
    authority_rank: int  # 1 (lowest) .. 5 (highest); deterministic rules outrank similarity
    version: str
    effective_from: str
    effective_to: str | None = None
    tenant_scope: str = "global"  # "global" | "tenant"
    description: str = ""


CUBES: dict[str, Cube] = {
    c.name: c
    for c in [
        Cube("terminology", "CMS / WHO reference data", 5, "FY2027", "2026-10-01", "2027-09-30",
             description="ICD-10-CM, CPT/HCPCS and code descriptors"),
        Cube("coding_guidance", "Coding governance", 5, "2026.4", "2026-01-01",
             description="Official coding guidelines, NCCI edits and internal coding policy"),
        Cube("payer_policy", "Payer / TPA schedules", 4, "2026.1", "2026-01-01",
             tenant_scope="tenant", description="Policy wordings, tariffs, sub-limits and waiting periods"),
        Cube("clinical_evidence", "Clinical governance", 3, "2026.1", "2026-01-01",
             tenant_scope="tenant", description="De-identified clinical notes and evidence spans"),
        Cube("workflow_history", "Operations", 2, "2026.1", "2026-01-01",
             tenant_scope="tenant", description="Human review decisions and coder corrections"),
        Cube("outcomes", "Quality", 1, "2026.1", "2026-01-01",
             tenant_scope="tenant", description="Claim outcomes and denial patterns"),
    ]
}


def cube(name: str) -> Cube:
    if name not in CUBES:
        raise KeyError(f"unknown cube {name!r}")
    return CUBES[name]
