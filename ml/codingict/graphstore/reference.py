"""Load date-of-service reference coding data into a GraphStore.

The code set is keyed twice: by fiscal-year edition (FY2026, FY2027) and by an inclusive
valid_from/valid_to window. Excludes1 notes from the CMS tabular XML and NCCI PTP/MUE
edits carry the same validity dates, so a query with `as_of=<date of service>` sees only
the rules in force that day. Combination codes such as E11.22 are marked on the code node
and linked to the component conditions they replace.

Raw NCCI files carry AMA CPT codes and are git-ignored; this module only reads them when
they are present locally (or when tests point `root` at a synthetic fixture).
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .. import codeset, kgraph, ncci, refdata

# Combination code -> the separate conditions it combines (ICD-10-CM Official Guidelines).
COMBINATION_CODES: dict[str, tuple[str, ...]] = {
    "E11.22": ("E11.9", "N18.9"),   # type 2 diabetes with diabetic CKD; N18.x adds stage
    "I11.0": ("I10", "I50.9"),      # hypertensive heart disease with heart failure
    "I12.9": ("I10", "N18.9"),      # hypertensive CKD
    "I13.0": ("I10", "I50.9", "N18.9"),
}

_CODE_TOKEN = re.compile(r"(?<![A-Z0-9])([A-TV-Z][0-9][0-9A-Z](?:\.[0-9A-Z]{1,4})?)")


def _codes(year: int, codes: dict[str, dict] | None) -> dict[str, dict]:
    if codes is not None:
        return codes
    return codeset._load(int(year))


def _notes(year: int, notes: dict[str, dict[str, list[str]]] | None = None) -> dict[str, dict[str, list[str]]]:
    if notes is not None:
        return notes
    base = refdata.ROOT / "icd10cm" / str(int(year))
    files = sorted(base.glob("*tabular*.xml")) if base.exists() else []
    return kgraph.parse_tabular(files[0].read_text(encoding="utf-8", errors="replace")) if files else {}


def _window(year: int) -> tuple[str, str]:
    return codeset.edition_window(int(year))


def codeset_nodes(year: int, codes: dict[str, dict] | None = None) -> list[dict]:
    """ICD-10-CM code nodes for one edition, valid across that edition's window."""
    codes = _codes(year, codes)
    start, end = _window(year)
    fiscal = f"FY{int(year)}"
    out = []
    for code, row in codes.items():
        node = {"id": code, "type": "code", "code": code, "title": row.get("title", ""),
                "billable": bool(row.get("billable")), "system": "ICD-10-CM",
                "edition": fiscal, "valid_from": start, "valid_to": end}
        if code in COMBINATION_CODES:
            node["combination"] = True
            node["combination_of"] = list(COMBINATION_CODES[code])
        out.append(node)
    return out


def _prefix_index(codes: dict[str, dict]) -> dict[str, list[str]]:
    idx: dict[str, list[str]] = {}
    for code in codes:
        compact = code.replace(".", "")
        for n in range(3, len(compact) + 1):
            idx.setdefault(compact[:n], []).append(code)
    return idx


def _exclude_targets(note: str, codes: dict[str, dict], by_prefix: dict[str, list[str]]) -> list[str]:
    found: set[str] = set()
    for token in _CODE_TOKEN.findall(note):
        token = token.rstrip(".")
        compact = token.replace(".", "")
        if token in codes and "." in token:
            found.add(token)
        else:
            # Bare categories (e.g. E10.-) and non-exact references cover the whole prefix.
            matches = by_prefix.get(compact, ())
            found.update(matches or ((token,) if token in codes else ()))
    return sorted(found)


def excludes1_edges(year: int, codes: dict[str, dict] | None = None,
                    notes: dict[str, dict[str, list[str]]] | None = None) -> list[dict]:
    """Dated EXCLUDES1 edges built from a CMS tabular XML (or supplied notes)."""
    codes = _codes(year, codes)
    notes = _notes(year, notes)
    start, end = _window(year)
    fiscal = f"FY{int(year)}"
    by_prefix = _prefix_index(codes)
    out, seen = [], set()
    for src, kinds in notes.items():
        if src not in codes:
            continue
        for note in kinds.get("EXCLUDES1", []):
            for dst in _exclude_targets(note, codes, by_prefix):
                if dst == src or (src, dst, note) in seen:
                    continue
                seen.add((src, dst, note))
                digest = hashlib.sha1(f"{src}|{dst}|{note}".encode(), usedforsecurity=False).hexdigest()[:10]
                out.append({
                    "id": f"excludes1:{fiscal}:{src}:{dst}:{digest}",
                    "source": src, "target": dst, "rel": "EXCLUDES1", "domain": "coding",
                    "edition": fiscal, "valid_from": start, "valid_to": end, "note": note,
                    "source_document": f"CMS ICD-10-CM tabular {fiscal}",
                })
    out.sort(key=lambda e: (e["source"], e["target"], e["id"]))
    return out


def combination_edges(year: int, codes: dict[str, dict] | None = None) -> list[dict]:
    codes = _codes(year, codes)
    start, end = _window(year)
    fiscal = f"FY{int(year)}"
    out = []
    for code, components in COMBINATION_CODES.items():
        if code not in codes:
            continue
        for component in components:
            if component not in codes:
                continue
            out.append({
                "id": f"combination:{fiscal}:{code}:{component}",
                "source": code, "target": component, "rel": "COMBINATION_OF", "domain": "coding",
                "edition": fiscal, "valid_from": start, "valid_to": end,
                "source_document": f"ICD-10-CM Official Guidelines {fiscal}",
            })
    return out


def coding_edges(year: int, codes: dict[str, dict] | None = None,
                 notes: dict[str, dict[str, list[str]]] | None = None) -> list[dict]:
    codes = _codes(year, codes)
    return combination_edges(year, codes) + excludes1_edges(year, codes, notes)


def ncci_nodes_edges(root: Path | None = None) -> tuple[list[dict], list[dict]]:
    """NCCI PTP and MUE graph data from the local quarter folders (empty when none exist)."""
    nodes: dict[str, dict] = {}
    edges: list[dict] = []
    for qdir in ncci.quarters(root):
        q = ncci.load_quarter(qdir)
        if q is None:
            continue
        start, end = q.effective_from, q.effective_to
        for c1, row in q.ptp.items():
            for c2, (mod, eff, dele, why) in row.items():
                valid_from = max(eff or start, start)
                valid_to = min(dele or end, end)
                if valid_from > valid_to:
                    continue
                edges.append({
                    "id": f"ncci-ptp:{q.quarter}:{c1}:{c2}:{valid_from}:{valid_to}",
                    "source": c1, "target": c2, "rel": "NCCI_PTP", "domain": "coding",
                    "quarter": q.quarter, "modifier_indicator": mod, "rationale": why,
                    "valid_from": valid_from, "valid_to": valid_to,
                    "source_document": f"CMS NCCI PTP practitioner edits {q.quarter}",
                })
        for code, (limit, indicator, why) in q.mue.items():
            clause = f"clause:ncci-mue:{q.quarter}:{code}"
            nodes[clause] = {
                "id": clause, "type": "clause", "code": code, "system": "HCPCS/CPT",
                "title": f"{code} MUE limit {limit}", "max_units": limit,
                "adjudication_indicator": indicator, "rationale": why,
                "valid_from": start, "valid_to": end,
                "source_document": f"CMS NCCI MUE practitioner table {q.quarter}",
            }
            edges.append({
                "id": f"ncci-mue:{q.quarter}:{code}",
                "source": code, "target": clause, "rel": "NCCI_MUE", "domain": "coding",
                "quarter": q.quarter, "max_units": limit, "adjudication_indicator": indicator,
                "rationale": why, "valid_from": start, "valid_to": end,
                "source_document": f"CMS NCCI MUE practitioner table {q.quarter}",
            })
    for e in edges:
        for endpoint in (e["source"], e["target"]):
            if endpoint not in nodes and not endpoint.startswith("clause:"):
                nodes[endpoint] = {"id": endpoint, "type": "code", "code": endpoint,
                                   "title": endpoint, "system": "HCPCS/CPT"}
    return list(nodes.values()), edges


def load_codeset(store, years: list[int] | None = None, include_excludes1: bool = True) -> dict:
    """Upsert loaded ICD-10-CM editions (code nodes, dated Excludes1 and combination edges)."""
    years = sorted(years) if years is not None else codeset.available()
    counts = {"years": [], "nodes": 0, "edges": 0}
    for year in years:
        nodes = codeset_nodes(year)
        edges = coding_edges(year) if include_excludes1 else combination_edges(year)
        got = store.upsert(nodes, edges)
        counts["years"].append(f"FY{year}")
        counts["nodes"] += got["nodes"]
        counts["edges"] += got["edges"]
    return counts


def load_ncci(store, root: Path | None = None) -> dict:
    """Upsert NCCI PTP/MUE nodes and dated edges from local quarter tables."""
    nodes, edges = ncci_nodes_edges(root)
    if not nodes and not edges:
        return {"nodes": 0, "edges": 0}
    return store.upsert(nodes, edges)


def load_reference(store, years: list[int] | None = None, include_ncci: bool = True,
                   ncci_root: Path | None = None) -> dict:
    out = load_codeset(store, years)
    if include_ncci:
        out["ncci"] = load_ncci(store, ncci_root)
    return out
