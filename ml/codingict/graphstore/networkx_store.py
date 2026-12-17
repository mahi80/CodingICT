"""Local NetworkX adapter behind the GraphStore protocol."""
from __future__ import annotations

import networkx as nx

from .schema import EVIDENCE_RELS, SchemaError, active_on, edition_of, validate_upsert


class NetworkXStore:
    def __init__(self):
        self._g = nx.MultiDiGraph()
        self._edge_seq = 0

    def upsert(self, nodes: list[dict], edges: list[dict]) -> dict:
        ns, es = validate_upsert(nodes, edges)
        known = set(self._g.nodes) | {n["id"] for n in ns}
        for e in es:
            if e["source"] not in known or e["target"] not in known:
                raise SchemaError(f"edge endpoint missing: {e['source']} -> {e['target']}")
        for n in ns:
            nid = n["id"]
            edition = n.get("edition") or ""
            if nid not in self._g:
                self._g.add_node(nid, id=nid, versions={})
            self._g.nodes[nid]["versions"][edition] = dict(n)
        for e in es:
            self._edge_seq += 1
            key = e.get("id") or f"e{self._edge_seq}"
            self._g.add_edge(e["source"], e["target"], key=key, **e)
        return {"nodes": len(ns), "edges": len(es)}

    @staticmethod
    def _view(data: dict, as_of=None) -> dict | None:
        versions = data.get("versions", {})
        if not versions:
            return {"id": data["id"]}
        if as_of in (None, ""):
            ed = sorted(versions)[-1]
            return dict(versions[ed])
        want = edition_of(as_of)
        if want in versions:
            view = dict(versions[want])
            return view if active_on(view, as_of) else None
        if "" in versions and active_on(versions[""], as_of):
            return dict(versions[""])
        return None

    def neighbors(self, id: str, rel: str | None = None, as_of=None) -> list[dict]:
        if id not in self._g:
            return []
        out = []
        incident = list(self._g.out_edges(id, data=True)) + list(self._g.in_edges(id, data=True))
        for u, v, data in incident:
            if rel is not None and data.get("rel") != rel:
                continue
            if not active_on(data, as_of):
                continue
            nid = v if u == id else u
            view = self._view(self._g.nodes[nid], as_of=as_of)
            if view is None:
                continue
            out.append({**view, "id": nid, "rel": data.get("rel"), "edge": dict(data)})
        out.sort(key=lambda x: (str(x["id"]), str(x["rel"])))
        return out

    def path(self, a: str, b: str) -> list[str]:
        if a not in self._g or b not in self._g:
            return []
        ug = self._g.to_undirected()
        try:
            return list(nx.shortest_path(ug, a, b))
        except nx.NetworkXNoPath:
            return []

    def evidence_for(self, encounter: str, code: str) -> list[dict]:
        out = []
        for u, v, data in self._g.edges(data=True):
            if data.get("encounter") != encounter:
                continue
            if data.get("rel") not in EVIDENCE_RELS:
                continue
            if u != code and v != code:
                continue
            out.append(dict(data))
        return out
