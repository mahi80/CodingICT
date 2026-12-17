"""Node/edge domains and validation for the graph store.

Terms (terminology, concepts) are global reference knowledge; coding and payer policy edges are dated because
rules change by edition; every patient-specific edge carries an encounter id and cited evidence.
"""
from __future__ import annotations

import datetime as dt

from .. import codeset

DOMAINS = ("terminology", "concepts", "coding", "payer_policy", "evidence")

NODE_TYPES = {
    "chapter", "code", "concept", "guideline", "policy", "clause", "tariff",
    "note", "span", "assertion", "check", "encounter", "outcome",
}

EDGE_TYPES = {
    "PARENT_OF": "terminology",
    "EXCLUDES1": "coding", "EXCLUDES2": "coding", "CODE_FIRST": "coding",
    "USE_ADDITIONAL": "coding", "CODE_ALSO": "coding", "DERIVED_FROM": "coding",
    "REQUIRES": "coding", "NCCI": "coding", "NCCI_PTP": "coding", "NCCI_MUE": "coding",
    "COMBINATION_OF": "coding", "CONCEPT_OF": "concepts", "HAS_CONCEPT": "concepts",
    "COVERS": "payer_policy", "EXCLUDES": "payer_policy", "LIMIT": "payer_policy",
    "TARIFF": "payer_policy", "WAITING_PERIOD": "payer_policy",
    "CONTAINS": "evidence", "SUPPORTS": "evidence", "QUALIFIES": "evidence", "FLAGS": "evidence",
}
EVIDENCE_RELS = {"CONTAINS", "SUPPORTS", "QUALIFIES", "FLAGS"}
DATED_DOMAINS = {"coding", "payer_policy"}
DATE_FIELDS = ("valid_from", "valid_to", "effective_from", "effective_to", "effective_date")
START_FIELDS = ("valid_from", "effective_from", "effective_date")
END_FIELDS = ("valid_to", "effective_to")


class SchemaError(ValueError):
    pass


def edition_of(as_of) -> str | None:
    if as_of in (None, ""):
        return None
    return f"FY{codeset.edition_for(as_of)}"


def _day(value, label: str) -> str:
    day = str(value)[:10]
    try:
        dt.date.fromisoformat(day)
    except ValueError as e:
        raise SchemaError(f"{label} must be an ISO date (YYYY-MM-DD), got {value!r}") from e
    return day


def _normalize_dates(out: dict, kind: str, ident: str) -> None:
    for key in DATE_FIELDS:
        if key in out and out[key] not in (None, ""):
            out[key] = _day(out[key], f"{kind} {ident} {key}")
        elif key in out:
            out.pop(key)
    for start_key, end_key in (("valid_from", "valid_to"), ("effective_from", "effective_to")):
        start, end = out.get(start_key), out.get(end_key)
        if start and end and start > end:
            raise SchemaError(f"{kind} {ident} has {start_key} after {end_key}")


def active_on(props: dict, as_of=None) -> bool:
    if as_of in (None, ""):
        return True
    day = str(as_of)[:10]
    for key in START_FIELDS:
        start = props.get(key)
        if start and str(start)[:10] > day:
            return False
    for key in END_FIELDS:
        end = props.get(key)
        if end and str(end)[:10] < day:
            return False
    ed = props.get("edition")
    if ed:
        want = edition_of(day)
        got = ed if str(ed).upper().startswith("FY") else f"FY{ed}"
        if got.upper() != want:
            return False
    return True


def normalize_node(node: dict) -> dict:
    if not isinstance(node, dict) or not node.get("id"):
        raise SchemaError("node needs an id")
    out = dict(node)
    kind = out.pop("kind", None) or out.get("type")
    if not kind:
        raise SchemaError(f"node {out['id']} needs a type")
    if kind not in NODE_TYPES:
        raise SchemaError(f"node {out['id']} has unknown type {kind!r}")
    out["type"] = kind
    out["tenant"] = str(out.get("tenant") or "global")
    if out.get("edition") is not None:
        ed = str(out["edition"])
        out["edition"] = ed if ed.upper().startswith("FY") else f"FY{ed}"
    _normalize_dates(out, "node", str(out["id"]))
    return out


def edge_domain(edge: dict) -> str | None:
    if edge.get("domain"):
        return edge["domain"]
    rel = edge.get("rel")
    if rel in EDGE_TYPES:
        return EDGE_TYPES[rel]
    if edge.get("encounter"):
        return "evidence"
    return None


def normalize_edge(edge: dict) -> dict:
    if not isinstance(edge, dict):
        raise SchemaError("edge must be a dict")
    out = dict(edge)
    src = out.get("source") or out.get("from")
    dst = out.get("target") or out.get("to")
    rel = out.get("rel") or out.get("type")
    if not src or not dst or not rel:
        raise SchemaError("edge needs source, target and rel")
    out["source"], out["target"], out["rel"] = src, dst, rel
    out.pop("from", None)
    out.pop("to", None)
    if out.get("domain") is None and edge_domain(out) is not None:
        out["domain"] = edge_domain(out)
    out["tenant"] = str(out.get("tenant") or "global")
    _normalize_dates(out, "edge", f"{out['source']}-[{out['rel']}]->{out['target']}")
    return out


def validate_edge(edge: dict) -> dict:
    out = normalize_edge(edge)
    domain = edge_domain(out)
    if domain is not None and domain not in DOMAINS:
        raise SchemaError(f"edge {out['source']}->{out['target']} has unknown domain {domain!r}")
    if domain in DATED_DOMAINS and not any(out.get(k) for k in START_FIELDS):
        raise SchemaError(
            f"edge {out['source']}-[{out['rel']}]->{out['target']} in domain {domain} needs an effective date "
            "(effective_from, effective_date or valid_from)")
    patient_specific = bool(out.get("encounter")) or domain == "evidence" or out["rel"] in EVIDENCE_RELS
    if patient_specific:
        if not out.get("encounter"):
            raise SchemaError(f"patient-specific edge {out['source']}->{out['target']} needs an encounter id")
        if not out.get("evidence"):
            raise SchemaError(f"patient-specific edge {out['source']}->{out['target']} needs evidence")
    return out


def validate_upsert(nodes: list[dict], edges: list[dict]) -> tuple[list[dict], list[dict]]:
    ns = [normalize_node(n) for n in (nodes or [])]
    es = [validate_edge(e) for e in (edges or [])]
    known = {n["id"] for n in ns}
    for e in es:
        if e["source"] not in known or e["target"] not in known:
            # Endpoints may already be stored; adapters check against their own node set, so only reject
            # when the edge is part of a batch that clearly references missing nodes? Keep adapter-side check.
            pass
    return ns, es
