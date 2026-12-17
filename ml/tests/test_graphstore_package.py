import json

import networkx as nx
import pytest

from codingict.graphstore import NeptuneStore, NetworkXStore
from codingict.graphstore.schema import SchemaError

EVIDENCE = [{"span": "13-35", "text": "Essential hypertension"}]


class MemoryCypher:
    """Tiny in-memory openCypher executor for the exact queries NeptuneStore emits."""

    def __init__(self):
        self.nodes: dict[str, dict] = {}
        self.edges: dict[str, dict] = {}

    def __call__(self, query: str, params: dict) -> list[dict]:
        if "UNWIND $nodes" in query:
            for n in params["nodes"]:
                self.nodes[n["key"]] = {"id": n["id"], "edition": n["edition"], "props": n["props"]}
            return []
        if "UNWIND $edges" in query:
            for e in params["edges"]:
                self.edges[e["key"]] = {"source": e["source"], "target": e["target"],
                                        "rel": e["rel"], "props": e["props"]}
            return []
        if "shortestPath" in query:
            g = nx.Graph()
            for e in self.edges.values():
                g.add_edge(e["source"], e["target"])
            if params["a"] not in g or params["b"] not in g:
                return []
            try:
                return [{"ids": nx.shortest_path(g, params["a"], params["b"])}]
            except nx.NetworkXNoPath:
                return []
        if "r.rel IN $rels" in query:
            return [{"source": e["source"], "target": e["target"], "rel": e["rel"], "props": e["props"]}
                    for e in self.edges.values() if e["rel"] in params["rels"]]
        if "MATCH (a:Entity {id: $id})" in query:
            out = []
            for e in self.edges.values():
                if params.get("rel") is not None and e["rel"] != params["rel"]:
                    continue
                if e["source"] == params["id"]:
                    other = e["target"]
                elif e["target"] == params["id"]:
                    other = e["source"]
                else:
                    continue
                for n in self.nodes.values():
                    if n["id"] == other:
                        out.append({"id": other, "edition": n["edition"], "props": n["props"],
                                    "rel": e["rel"], "edge": e["props"]})
            return out
        raise AssertionError(f"unexpected query: {query}")


@pytest.fixture(params=["networkx", "neptune"])
def store(request):
    return NetworkXStore() if request.param == "networkx" else NeptuneStore(MemoryCypher())


def _base_graph(store):
    store.upsert(
        [
            {"id": "A", "type": "concept", "title": "Root"},
            {"id": "B", "type": "code", "title": "Essential hypertension"},
            {"id": "C", "type": "policy", "title": "Coverage clause"},
            {"id": "span:1", "type": "span", "text": "Essential hypertension"},
        ],
        [
            {"source": "A", "target": "B", "rel": "PARENT_OF"},
            {"source": "B", "target": "C", "rel": "COVERS", "effective_from": "2026-01-01",
             "effective_to": "2026-12-31", "clause": "3.2"},
            {"source": "span:1", "target": "B", "rel": "SUPPORTS", "encounter": "e1", "evidence": EVIDENCE},
        ],
    )


def test_G1_both_adapters_pass_shared_contract(store):
    _base_graph(store)
    assert {n["id"] for n in store.neighbors("A")} == {"B"}
    b_n = {n["id"]: n for n in store.neighbors("B", rel="PARENT_OF")}
    assert b_n["A"]["rel"] == "PARENT_OF" and b_n["A"]["title"] == "Root"
    assert {n["id"] for n in store.neighbors("B", rel="COVERS")} == {"C"}
    assert store.path("A", "C") == ["A", "B", "C"]
    ev = store.evidence_for("e1", "B")
    assert len(ev) == 1 and ev[0]["rel"] == "SUPPORTS" and ev[0]["evidence"] == EVIDENCE
    assert store.evidence_for("e2", "B") == []
    assert store.neighbors("missing") == [] and store.path("A", "missing") == []


def test_G2_dated_domains_require_effective_date(store):
    store.upsert([{"id": "A", "type": "code"}, {"id": "B", "type": "code"}], [])
    with pytest.raises(SchemaError, match="effective date"):
        store.upsert([], [{"source": "A", "target": "B", "rel": "EXCLUDES1"}])
    with pytest.raises(SchemaError, match="effective date"):
        store.upsert([], [{"source": "A", "target": "B", "rel": "COVERS", "domain": "payer_policy"}])
    store.upsert([], [{"source": "A", "target": "B", "rel": "EXCLUDES1", "effective_from": "2026-10-01"}])
    assert {n["id"] for n in store.neighbors("A", rel="EXCLUDES1")} == {"B"}


def test_G3_neighbors_as_of_returns_edition_in_force(store):
    store.upsert(
        [{"id": "ROOT", "type": "chapter", "title": "Endocrine"},
         {"id": "E11.9", "type": "code", "edition": "FY2026", "title": "Type 2 diabetes (old text)"},
         {"id": "E11.9", "type": "code", "edition": "FY2027", "title": "Type 2 diabetes (current text)"}],
        [{"source": "ROOT", "target": "E11.9", "rel": "PARENT_OF",
          "effective_from": "2025-10-01", "effective_to": "2026-09-30"},
         {"source": "ROOT", "target": "E11.9", "rel": "PARENT_OF",
          "effective_from": "2026-10-01", "effective_to": "2027-09-30"}],
    )
    old = store.neighbors("ROOT", as_of="2026-01-15")
    new = store.neighbors("ROOT", as_of="2026-11-15")
    assert [n["title"] for n in old] == ["Type 2 diabetes (old text)"]
    assert [n["title"] for n in new] == ["Type 2 diabetes (current text)"]
    assert store.neighbors("ROOT", as_of="2024-01-01") == []


def test_G4_patient_specific_edges_need_encounter_and_evidence(store):
    store.upsert([{"id": "span:1", "type": "span"}, {"id": "I10", "type": "code"}], [])
    with pytest.raises(SchemaError, match="evidence"):
        store.upsert([], [{"source": "span:1", "target": "I10", "rel": "SUPPORTS", "encounter": "e1"}])
    with pytest.raises(SchemaError, match="encounter"):
        store.upsert([], [{"source": "span:1", "target": "I10", "rel": "SUPPORTS", "evidence": EVIDENCE}])
    store.upsert([], [{"source": "span:1", "target": "I10", "rel": "SUPPORTS",
                       "encounter": "e1", "evidence": EVIDENCE}])
    assert store.evidence_for("e1", "I10")[0]["evidence"] == EVIDENCE


def test_adapter_stores_are_isolated_and_json_roundtrip_for_neptune():
    mem = MemoryCypher()
    ns = NeptuneStore(mem)
    _base_graph(ns)
    assert all(isinstance(v["props"], str) and json.loads(v["props"]) for v in mem.nodes.values())
    assert {n["id"] for n in NetworkXStore().neighbors("A")} == set()
