"""Local NetworkX adapter behind the GraphStore protocol."""
from __future__ import annotations

import networkx as nx

from .schema import EVIDENCE_RELS, SchemaError, active_on, edition_of, validate_upsert


class NetworkXStore:
    def __init__(self, tenant: str | None = None):
        if tenant is not None and (not isinstance(tenant, str) or not tenant.strip() or tenant == "global"):
            raise ValueError("tenant-bound graph store needs a tenant id")
        self.tenant = tenant
        self._g = nx.MultiDiGraph()
        self._edge_seq = 0

    def _scope(self, item: dict) -> dict:
        out = dict(item)
        t = out.get("tenant")
        if self.tenant is None:
            if t not in (None, "", "global"):
                raise SchemaError("tenant-scoped graph data needs a tenant-bound store")
            out["tenant"] = "global"
        else:
            if t not in (None, "", "global") and t != self.tenant:
                raise SchemaError(f"tenant {self.tenant!r} cannot write {t!r} graph data")
            out["tenant"] = "global" if t == "global" else self.tenant
        return out

    def _visible(self, tenant: str | None) -> bool:
        tenant = tenant or "global"
        return tenant == "global" or (self.tenant is not None and tenant == self.tenant)

    def upsert(self, nodes: list[dict], edges: list[dict]) -> dict:
        ns, es = validate_upsert([self._scope(n) for n in (nodes or [])],
                                 [self._scope(e) for e in (edges or [])])
        known = set(self._g.nodes) | {n["id"] for n in ns}
        for e in es:
            if e["source"] not in known or e["target"] not in known:
                raise SchemaError(f"edge endpoint missing: {e['source']} -> {e['target']}")
        for n in ns:
            nid = n["id"]
            edition = n.get("edition") or ""
            if nid not in self._g:
                self._g.add_node(nid, id=nid, versions={})
            self._g.nodes[nid]["versions"][(n.get("tenant") or "global", edition)] = dict(n)
            # node-level tenant is the union of its version tenants for path filtering
            tenants = {t for t, _ in self._g.nodes[nid]["versions"]}
            self._g.nodes[nid]["tenant"] = self.tenant if self.tenant in tenants else "global"
        for e in es:
            self._edge_seq += 1
            key = e.get("id") or f"e{self._edge_seq}"
            self._g.add_edge(e["source"], e["target"], key=key, **e)
        return {"nodes": len(ns), "edges": len(es)}

    def _view(self, data: dict, as_of=None, tenant: str | None = None) -> dict | None:
        versions = data.get("versions", {})
        if not versions:
            return {"id": data["id"]}
        bound = self.tenant if tenant is None else tenant

        def visible_tenant(t):
            t = t or "global"
            return t == "global" or (bound is not None and t == bound)

        cands = [(t, ed, v) for (t, ed), v in versions.items() if visible_tenant(t)]
        if not cands:
            return None
        if as_of in (None, ""):
            _, _, view = max(cands, key=lambda x: (x[0] != "global", x[1]))
            return dict(view)
        want = edition_of(as_of)
        exact = [x for x in cands if x[1] == want and active_on(x[2], as_of)]
        if exact:
            _, _, view = max(exact, key=lambda x: x[0] != "global")
            return dict(view)
        fallback = [x for x in cands if x[1] == "" and active_on(x[2], as_of)]
        if fallback:
            _, _, view = max(fallback, key=lambda x: x[0] != "global")
            return dict(view)
        return None

    def neighbors(self, id: str, rel: str | None = None, as_of=None) -> list[dict]:
        if id not in self._g:
            return []
        if self._view(self._g.nodes[id], as_of=as_of) is None:
            return []
        out = []
        incident = list(self._g.out_edges(id, data=True)) + list(self._g.in_edges(id, data=True))
        for u, v, data in incident:
            if rel is not None and data.get("rel") != rel:
                continue
            if not self._visible(data.get("tenant")):
                continue
            if not active_on(data, as_of):
                continue
            nid = v if u == id else u
            view = self._view(self._g.nodes[nid], as_of=as_of)
            if view is None or not self._visible(view.get("tenant")):
                continue
            out.append({**view, "id": nid, "rel": data.get("rel"), "edge": dict(data)})
        out.sort(key=lambda x: (str(x["id"]), str(x["rel"])))
        return out

    def path(self, a: str, b: str, as_of=None) -> list[str]:
        if a not in self._g or b not in self._g:
            return []
        if self._view(self._g.nodes[a], as_of=as_of) is None or self._view(self._g.nodes[b], as_of=as_of) is None:
            return []
        ug = nx.Graph()
        for nid, data in self._g.nodes(data=True):
            if self._view(data, as_of=as_of) is not None:
                ug.add_node(nid)
        for u, v, data in self._g.edges(data=True):
            if not self._visible(data.get("tenant")):
                continue
            if not active_on(data, as_of):
                continue
            if u in ug and v in ug:
                ug.add_edge(u, v)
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
            if not self._visible(data.get("tenant")):
                continue
            if u != code and v != code:
                continue
            out.append(dict(data))
        return out
