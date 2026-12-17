"""Package 7 T1: cross-tenant isolation fails closed in the vector and graph stores."""

from __future__ import annotations

import json

import pytest

from codingict.graphstore import NeptuneStore, NetworkXStore
from codingict.graphstore.schema import SchemaError
from codingict.retrieval import CubeRetriever, RetrievalIndex


# --------------------------------------------------------------------------- vector store
def test_vector_store_bound_tenant_fails_closed_and_stamps_scoped_cubes():
    idx = RetrievalIndex()
    idx.add_document("global-guide", "Hypertension coding guidance for everyone.",
                     cube="coding_guidance", source="manual", license="public-domain",
                     effective_from="2026-01-01")
    idx.add_document("alpha-policy", "Hypertension alpha tenant policyword cap.",
                     cube="payer_policy", source="alpha", license="licensed", tenant="alpha",
                     effective_from="2026-01-01")
    idx.add_document("beta-policy", "Hypertension beta tenant policyword cap.",
                     cube="payer_policy", source="beta", license="licensed", tenant="beta",
                     effective_from="2026-01-01")

    alpha_idx = RetrievalIndex(tenant="alpha")
    alpha_idx.add_document("alpha-payer-policy", "Hypertension alpha payer tenant rule.",
                           cube="payer_policy", source="alpha schedule", license="licensed",
                           effective_from="2026-01-01")
    assert alpha_idx.chunks["alpha-payer-policy#000"]["tenant"] == "alpha"
    with pytest.raises(PermissionError):
        alpha_idx.add_document("stolen", "Hypertension beta data.", cube="payer_policy",
                               source="beta", license="licensed", tenant="beta")
    with pytest.raises(PermissionError):
        alpha_idx.add_document("stolen2", "Hypertension beta data.", cube="coding_guidance",
                               source="beta", license="public-domain", tenant="beta")

    alpha = CubeRetriever(alpha_idx)
    hits = alpha.search({"task": "hypertension alpha payer policyword", "k": 10})
    assert hits and all(r["tenant"] in ("global", "alpha") for r in hits)
    assert all("beta" not in r["chunk_id"] for r in hits)
    # Asking a bound retriever for another tenant fails closed instead of widening scope.
    assert alpha.search({"task": "hypertension beta policyword", "tenant": "beta", "k": 10}) == []
    with pytest.raises(PermissionError):
        CubeRetriever(alpha_idx, tenant="beta")
    with pytest.raises(ValueError):
        RetrievalIndex(tenant="global")

    shared = CubeRetriever(idx)
    anon = shared.search({"task": "hypertension policyword", "k": 10})
    assert all(r["tenant"] == "global" for r in anon)
    assert shared.search({"task": "hypertension beta policyword", "tenant": "alpha", "k": 10})
    assert all(r["tenant"] != "beta" for r in shared.search({"task": "hypertension policyword", "tenant": "alpha", "k": 10}))


# --------------------------------------------------------------------------- graph store
def _tenant_graph(store, tenant: str | None):
    node = {"id": "SHARED", "type": "code"}
    leaf = {"id": f"{tenant or 'shared'}-LEAF", "type": "code"}
    edge = {"source": "SHARED", "target": leaf["id"], "rel": "PARENT_OF"}
    store.upsert([node, leaf], [edge])


def test_graphstore_networkx_bound_tenant_is_isolated_and_rejects_cross_tenant_writes():
    alpha = NetworkXStore(tenant="alpha")
    beta = NetworkXStore(tenant="beta")
    global_store = NetworkXStore()
    global_store.upsert([{"id": "G", "type": "code"}], [])
    _tenant_graph(alpha, "alpha")
    _tenant_graph(beta, "beta")
    assert {n["id"] for n in alpha.neighbors("SHARED")} == {"alpha-LEAF"}
    assert {n["id"] for n in beta.neighbors("SHARED")} == {"beta-LEAF"}
    assert alpha.path("SHARED", "beta-LEAF") == []
    with pytest.raises(SchemaError):
        alpha.upsert([{"id": "x", "type": "code", "tenant": "beta"}], [])
    with pytest.raises(SchemaError):
        alpha.upsert([{"id": "y", "type": "code"}],
                     [{"source": "SHARED", "target": "alpha-LEAF", "rel": "PARENT_OF", "tenant": "beta"}])
    with pytest.raises(SchemaError):
        global_store.upsert([{"id": "z", "type": "code", "tenant": "alpha"}], [])
    assert global_store.neighbors("SHARED") == []
    with pytest.raises(ValueError):
        NetworkXStore(tenant="global")


class _TenantCypher:
    """In-memory executor that applies the tenant predicates exactly like Neptune would."""

    def __init__(self):
        self.nodes: dict[str, dict] = {}
        self.edges: dict[str, dict] = {}

    @staticmethod
    def _visible(props: dict, tenant: str) -> bool:
        return props.get("tenant", "global") == "global" or props.get("tenant") == tenant

    def __call__(self, query: str, params: dict) -> list[dict]:
        if "UNWIND $nodes" in query:
            for n in params["nodes"]:
                self.nodes[n["key"]] = dict(n)
            return []
        if "UNWIND $edges" in query:
            for e in params["edges"]:
                self.edges[e["key"]] = dict(e)
            return []
        if "shortestPath" in query:
            tenant = params["tenant"]
            visible_ids = {n["id"] for n in self.nodes.values()
                           if self._visible(json.loads(n["props"]), tenant)}
            g: dict[str, set[str]] = {}
            for e in self.edges.values():
                if not self._visible(json.loads(e["props"]), tenant):
                    continue
                if e["source"] not in visible_ids or e["target"] not in visible_ids:
                    continue
                g.setdefault(e["source"], set()).add(e["target"])
                g.setdefault(e["target"], set()).add(e["source"])
            if params["a"] not in g or params["b"] not in g:
                return []
            queue, seen = [[params["a"]]], {params["a"]}
            while queue:
                path = queue.pop(0)
                if path[-1] == params["b"]:
                    return [{"ids": path}]
                for nxt in g.get(path[-1], ()):
                    if nxt not in seen:
                        seen.add(nxt)
                        queue.append(path + [nxt])
            return []
        if "r.rel IN $rels" in query:
            tenant = params["tenant"]
            return [{"source": e["source"], "target": e["target"], "rel": e["rel"], "props": e["props"]}
                    for e in self.edges.values() if e["rel"] in params["rels"]
                    and self._visible(json.loads(e["props"]), tenant)]
        if "MATCH (a:Entity {id: $id})" in query:
            tenant = params["tenant"]
            out = []
            for e in self.edges.values():
                if params.get("rel") is not None and e["rel"] != params["rel"]:
                    continue
                if not self._visible(json.loads(e["props"]), tenant):
                    continue
                if e["source"] == params["id"]:
                    other = e["target"]
                elif e["target"] == params["id"]:
                    other = e["source"]
                else:
                    continue
                for n in self.nodes.values():
                    if n["id"] == other and self._visible(json.loads(n["props"]), tenant):
                        out.append({"id": other, "edition": n["edition"], "props": n["props"],
                                    "rel": e["rel"], "edge": e["props"]})
            return out
        raise AssertionError(f"unexpected query: {query}")


def test_graphstore_neptune_bound_tenant_fails_closed_on_shared_backend():
    runner = _TenantCypher()
    alpha = NeptuneStore(runner, tenant="alpha")
    beta = NeptuneStore(runner, tenant="beta")
    _tenant_graph(alpha, "alpha")
    _tenant_graph(beta, "beta")
    assert {n["id"] for n in alpha.neighbors("SHARED")} == {"alpha-LEAF"}
    assert {n["id"] for n in beta.neighbors("SHARED")} == {"beta-LEAF"}
    assert alpha.path("SHARED", "beta-LEAF") == []
    assert alpha.path("SHARED", "alpha-LEAF") == ["SHARED", "alpha-LEAF"]

    alpha.upsert([{"id": "span:alpha", "type": "span"}, {"id": "alpha-LEAF", "type": "code"}],
                 [{"source": "span:alpha", "target": "alpha-LEAF", "rel": "SUPPORTS",
                   "encounter": "e1", "evidence": [{"span": "0-4", "text": "text"}]}])
    beta.upsert([{"id": "span:beta", "type": "span"}, {"id": "beta-LEAF", "type": "code"}],
                [{"source": "span:beta", "target": "beta-LEAF", "rel": "SUPPORTS",
                  "encounter": "e1", "evidence": [{"span": "0-4", "text": "text"}]}])
    assert alpha.evidence_for("e1", "alpha-LEAF") and not alpha.evidence_for("e1", "beta-LEAF")
    assert beta.evidence_for("e1", "beta-LEAF") and not beta.evidence_for("e1", "alpha-LEAF")
    with pytest.raises(SchemaError):
        alpha.upsert([{"id": "x", "type": "code", "tenant": "beta"}], [])
    with pytest.raises(ValueError):
        NeptuneStore(runner, tenant="global")
