"""Open-source knowledge graph layer (NetworkX in memory, no graph server needed).

Two graphs, kept apart as the blueprint asks:
  * terminology graph: ICD-10-CM chapter -> block -> category -> code, plus Excludes1/Excludes2/Code-first/
    Use-additional-code notes when the CMS tabular XML is present. Reference data only, no patient data.
  * evidence graph: one encounter's note, spans, assertions and codes, built from a stored result.

GraphStore-style functions keep callers independent of the engine. If volume ever justifies a server, the same
nodes/edges load into Apache AGE (PostgreSQL) or Memgraph with a bulk loader; nothing else needs to change.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path

import networkx as nx

from . import refdata

# ICD-10-CM chapters by first letter and category number (CMS chapter list).
CHAPTERS = [("A00", "B99", "1", "Infectious and parasitic diseases"), ("C00", "D49", "2", "Neoplasms"),
            ("D50", "D89", "3", "Blood and immune disorders"), ("E00", "E89", "4", "Endocrine, nutritional, metabolic"),
            ("F01", "F99", "5", "Mental and behavioural disorders"), ("G00", "G99", "6", "Nervous system"),
            ("H00", "H59", "7", "Eye and adnexa"), ("H60", "H95", "8", "Ear and mastoid"),
            ("I00", "I99", "9", "Circulatory system"), ("J00", "J99", "10", "Respiratory system"),
            ("K00", "K95", "11", "Digestive system"), ("L00", "L99", "12", "Skin and subcutaneous tissue"),
            ("M00", "M99", "13", "Musculoskeletal and connective tissue"), ("N00", "N99", "14", "Genitourinary system"),
            ("O00", "O9A", "15", "Pregnancy, childbirth, puerperium"), ("P00", "P96", "16", "Perinatal conditions"),
            ("Q00", "Q99", "17", "Congenital malformations"), ("R00", "R99", "18", "Symptoms and abnormal findings"),
            ("S00", "T88", "19", "Injury, poisoning, external causes"), ("V00", "Y99", "20", "External causes of morbidity"),
            ("Z00", "Z99", "21", "Factors influencing health status"), ("U00", "U85", "22", "Codes for special purposes")]
NOTE_KINDS = {"excludes1": "EXCLUDES1", "excludes2": "EXCLUDES2", "codeFirst": "CODE_FIRST",
              "useAdditionalCode": "USE_ADDITIONAL", "codeAlso": "CODE_ALSO"}


def chapter_of(code: str) -> tuple[str, str] | None:
    cat = code.replace(".", "")[:3]
    for lo, hi, num, name in CHAPTERS:
        if lo <= cat <= hi:
            return num, name
    return None


def parent_of(code: str) -> str:
    """Parent in the code tree: A00.123 -> A00.12 -> A00.1 -> A00 (category)."""
    if "." not in code:
        return ""
    stem = code[:-1]
    return stem[:-1] if stem.endswith(".") else stem


def parse_tabular(xml_text: str) -> dict[str, dict[str, list[str]]]:
    """CMS tabular XML -> {code: {EXCLUDES1: [...], ...}}. Notes name codes or ranges; we keep the code text."""
    root = ET.fromstring(xml_text)
    out: dict[str, dict[str, list[str]]] = {}
    for d in root.iter("diag"):
        name = d.findtext("name")
        if not name:
            continue
        notes: dict[str, list[str]] = {}
        for tag, kind in NOTE_KINDS.items():
            for block in d.findall(tag):
                for n in block.findall("note"):
                    # the text is a description; the code, when given, is in parentheses or a following code tag
                    notes.setdefault(kind, []).append((n.text or "").strip())
        if notes:
            out[name] = notes
    return out


def build_icd_graph(codes: dict[str, dict], notes: dict[str, dict[str, list[str]]] | None = None) -> nx.DiGraph:
    g = nx.DiGraph()
    for lo, hi, num, name in CHAPTERS:
        g.add_node(f"ch:{num}", kind="chapter", title=name, range=f"{lo}-{hi}")
    for code, row in codes.items():
        g.add_node(code, kind="code", title=row["title"], billable=row["billable"])
    g.add_node("ch:other", kind="chapter", title="Other / special purposes", range="")
    for code in list(codes):
        child = code
        while True:  # walk up, creating intermediate nodes the file only implies (M97.8X, O32.0X ...)
            p = parent_of(child)
            if not p:
                ch = chapter_of(child)
                g.add_edge(f"ch:{ch[0]}" if ch else "ch:other", child, rel="PARENT_OF")
                break
            if p not in g:
                g.add_node(p, kind="code", title="", billable=False, implied=True)
            elif g.has_edge(p, child):
                break
            g.add_edge(p, child, rel="PARENT_OF")
            child = p
    for code, kinds in (notes or {}).items():
        if code in g:
            g.nodes[code]["notes"] = kinds
    return g


@lru_cache(maxsize=1)
def icd_graph() -> nx.DiGraph:
    year, codes = refdata.icd10cm()
    notes: dict = {}
    for f in sorted((refdata.ROOT / "icd10cm" / year).glob("*tabular*.xml")) if year else []:
        notes = parse_tabular(f.read_text(encoding="utf-8", errors="replace"))
        break
    g = build_icd_graph(codes, notes)
    g.graph["year"] = year
    return g


def specific_children(g: nx.DiGraph, code: str, limit: int = 6) -> list[dict]:
    """Billable codes below `code`. Empty when the code is already a billable leaf."""
    if code not in g:
        return []
    out = [n for n in nx.descendants(g, code) if g.nodes[n].get("billable")]
    return [{"code": n, "title": g.nodes[n]["title"]} for n in sorted(out)[:limit]]


_CODE_TOKEN = re.compile(r"[A-Z][0-9][0-9A-Z](?:\.[0-9A-Z]*)?")


def _excludes1_notes(g: nx.DiGraph, code: str) -> list[str]:
    """Excludes1 notes on the code and on every ancestor: a note on E11 applies to E11.9 and everything below it."""
    nodes = [code] + [n for n in nx.ancestors(g, code) if not str(n).startswith("ch:")] if code in g else []
    return [n for c in nodes for n in g.nodes[c].get("notes", {}).get("EXCLUDES1", [])]


def conflicts(g: nx.DiGraph, selected: list[str]) -> list[dict]:
    """Pairs of selected codes where an Excludes1 note (on either code or a parent) names the other, as a code,
    a prefix like E10.-, or a category. Reported once per pair."""
    found, seen = [], set()
    for a in selected:
        for note in _excludes1_notes(g, a):
            named = [t.rstrip(".") for t in _CODE_TOKEN.findall(note)]
            for b in selected:
                if b != a and any(b.startswith(t) for t in named) and frozenset((a, b)) not in seen:
                    seen.add(frozenset((a, b)))
                    found.append({"a": a, "b": b, "note": note})
    return found


def neighbourhood(g: nx.DiGraph, code: str) -> dict:
    if code not in g:
        return {"code": code, "found": False}
    anc = [n for n in nx.ancestors(g, code)]
    return {"code": code, "found": True, "title": g.nodes[code].get("title"), "billable": g.nodes[code].get("billable"),
            "path": sorted(anc, key=lambda n: (n.startswith("ch:") is False, len(n))),
            "children": [{"code": c, "title": g.nodes[c].get("title"), "billable": g.nodes[c].get("billable")}
                         for c in sorted(g.successors(code))][:50], "notes": g.nodes[code].get("notes", {})}


def reconcile(g: nx.DiGraph, source_codes: dict[str, dict]) -> dict:
    """Source-to-graph report: every source row accounted for, nothing dangling."""
    graph_codes = {n for n, d in g.nodes(data=True) if d.get("kind") == "code" and not d.get("implied")}
    missing = sorted(set(source_codes) - graph_codes)
    extra = sorted(graph_codes - set(source_codes))
    orphans = [n for n in g if g.in_degree(n) == 0 and not str(n).startswith("ch:")]
    return {"source_rows": len(source_codes), "in_graph": len(graph_codes & set(source_codes)), "missing": missing[:20],
            "unexpected": extra[:20], "implied_parents": sum(1 for _, d in g.nodes(data=True) if d.get("implied")),
            "orphans": orphans[:20], "edges": g.number_of_edges(), "ok": not missing and not extra and not orphans}


def evidence_graph(view: dict) -> dict:
    """Encounter evidence graph from a stored view: note -> span -> assertion -> code, with the decision on top."""
    r = view.get("result") or {}
    nodes: dict[str, dict] = {"note": {"kind": "note", "label": f"Note {view.get('encounter_id', '')}"}}
    edges: list[dict] = []
    status = {a["code"]: a for a in r.get("assertions") or []}
    for c in r.get("codes", []):
        code = c["code"]
        nodes[code] = {"kind": "code", "label": code, "title": c.get("title"), "source": c.get("source"),
                       "confidence": c.get("confidence")}
        for i, ev in enumerate(c.get("evidence") or []):
            sid = f"span:{ev['start']}-{ev['end']}"
            nodes[sid] = {"kind": "span", "label": ev["text"], "start": ev["start"], "end": ev["end"]}
            edges.append({"from": "note", "to": sid, "rel": "CONTAINS"})
            edges.append({"from": sid, "to": code, "rel": "SUPPORTS", "weight": ev.get("weight")})
        a = status.get(code)
        if a:
            nodes[f"assert:{code}"] = {"kind": "assertion", "label": a["status"]}
            edges.append({"from": f"assert:{code}", "to": code, "rel": "QUALIFIES"})
    for f in r.get("validation") or []:
        fid = f"check:{f['id']}"
        nodes[fid] = {"kind": "check", "label": f["message"], "severity": f["severity"]}
        if f.get("code"):
            edges.append({"from": fid, "to": f["code"], "rel": "FLAGS"})
    return {"nodes": [{"id": k, **v} for k, v in nodes.items()], "edges": edges}
