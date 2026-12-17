"""openCypher adapter for Amazon Neptune (or any openCypher endpoint).

The adapter emits parameterised openCypher and delegates transport to the injected `runner(query, params)`.
A local deployment can pass a runner backed by an in-memory graph; production passes a signed HTTPS client for
the Neptune cluster chosen in the cloud decision.
"""
from __future__ import annotations

import json

from .schema import EVIDENCE_RELS, SchemaError, active_on, edition_of, normalize_node, validate_edge


class NeptuneStore:
    def __init__(self, runner, tenant: str | None = None):
        if tenant is not None and (not isinstance(tenant, str) or not tenant.strip() or tenant == "global"):
            raise ValueError("tenant-bound graph store needs a tenant id")
        self._runner = runner.run if hasattr(runner, "run") else runner
        self.tenant = tenant

    def _run(self, query: str, params: dict) -> list[dict]:
        return list(self._runner(query, params) or [])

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

    def _read_tenant(self) -> str:
        return self.tenant or ""

    def upsert(self, nodes: list[dict], edges: list[dict]) -> dict:
        ns = [normalize_node(self._scope(n)) for n in (nodes or [])]
        es = [validate_edge(self._scope(e)) for e in (edges or [])]
        if ns:
            rows = [{"key": f"{n.get('tenant', 'global')}|{n['id']}|{n.get('edition') or ''}", "id": n["id"],
                     "edition": n.get("edition") or "", "tenant": n.get("tenant", "global"),
                     "props": json.dumps(n)} for n in ns]
            self._run(
                "UNWIND $nodes AS n MERGE (x:Entity {key: n.key}) "
                "SET x.id = n.id, x.edition = n.edition, x.tenant = n.tenant, x.props = n.props",
                {"nodes": rows},
            )
        if es:
            rows = [{"key": e.get("id") or "|".join(str(x) for x in (
                        e.get("tenant", "global"), e["source"], e["rel"], e["target"],
                        e.get("valid_from", ""), e.get("valid_to", ""),
                        e.get("effective_from", ""), e.get("effective_to", ""), e.get("edition", ""))),
                     "source": e["source"], "target": e["target"], "rel": e["rel"],
                     "tenant": e.get("tenant", "global"), "props": json.dumps(e)} for e in es]
            self._run(
                "UNWIND $edges AS e MATCH (a:Entity {id: e.source}), (b:Entity {id: e.target}) "
                "MERGE (a)-[r:LINK {key: e.key}]->(b) "
                "SET r.rel = e.rel, r.tenant = e.tenant, r.props = e.props",
                {"edges": rows},
            )
        return {"nodes": len(ns), "edges": len(es)}

    @staticmethod
    def _view(versions: dict, as_of=None) -> dict | None:
        if not versions:
            return None
        if as_of in (None, ""):
            return dict(versions[sorted(versions)[-1]])
        want = edition_of(as_of)
        if want in versions and active_on(versions[want], as_of):
            return dict(versions[want])
        if "" in versions and active_on(versions[""], as_of):
            return dict(versions[""])
        return None

    def neighbors(self, id: str, rel: str | None = None, as_of=None) -> list[dict]:
        tenant = self._read_tenant()
        rows = self._run(
            "MATCH (a:Entity {id: $id})-[r:LINK]-(b:Entity) "
            "WHERE ($rel IS NULL OR r.rel = $rel) "
            "AND (a.tenant = 'global' OR a.tenant = $tenant) "
            "AND (r.tenant = 'global' OR r.tenant = $tenant) "
            "AND (b.tenant = 'global' OR b.tenant = $tenant) "
            "RETURN b.id AS id, b.edition AS edition, b.props AS props, r.rel AS rel, r.props AS edge",
            {"id": id, "rel": rel, "tenant": tenant},
        )
        grouped: dict[str, dict] = {}
        for row in rows:
            nid = row["id"]
            props = json.loads(row["props"]) if isinstance(row["props"], str) else dict(row["props"])
            edge = json.loads(row["edge"]) if isinstance(row.get("edge"), str) else dict(row.get("edge") or {})
            if not self._visible(props.get("tenant")) or not self._visible(edge.get("tenant")):
                continue  # defence in depth if the backend returns an unfiltered row
            if not active_on(edge, as_of):
                continue
            versions = grouped.setdefault(nid, {"versions": {}, "rels": {}})
            versions["versions"][row.get("edition") or ""] = props
            rel_key = (row["rel"], json.dumps(edge, sort_keys=True, default=str))
            versions["rels"][rel_key] = (row["rel"], edge)
        out = []
        for nid, data in grouped.items():
            view = self._view(data["versions"], as_of)
            if view is None:
                continue
            for r, edge in data["rels"].values():
                out.append({**view, "id": nid, "rel": r, "edge": edge})
        out.sort(key=lambda x: (str(x["id"]), str(x["rel"])))
        return out

    def path(self, a: str, b: str, as_of=None) -> list[str]:
        if as_of not in (None, ""):
            # Date-filtered traversal: walk active neighbors in Python so both adapters agree.
            queue: list[list[str]] = [[a]]
            seen = {a}
            while queue:
                route = queue.pop(0)
                if route[-1] == b:
                    return route
                for item in self.neighbors(route[-1], as_of=as_of):
                    nxt = item["id"]
                    if nxt not in seen:
                        seen.add(nxt)
                        queue.append(route + [nxt])
            return []
        tenant = self._read_tenant()
        rows = self._run(
            "MATCH p = shortestPath((a:Entity {id: $a})-[:LINK*..15]-(b:Entity {id: $b})) "
            "WHERE (a.tenant = 'global' OR a.tenant = $tenant) "
            "AND (b.tenant = 'global' OR b.tenant = $tenant) "
            "AND all(x IN nodes(p) WHERE x.tenant = 'global' OR x.tenant = $tenant) "
            "AND all(r IN relationships(p) WHERE r.tenant = 'global' OR r.tenant = $tenant) "
            "RETURN [x IN nodes(p) | x.id] AS ids",
            {"a": a, "b": b, "tenant": tenant},
        )
        return list(rows[0]["ids"]) if rows else []

    def evidence_for(self, encounter: str, code: str) -> list[dict]:
        tenant = self._read_tenant()
        rows = self._run(
            "MATCH (a:Entity)-[r:LINK]->(b:Entity) "
            "WHERE r.rel IN $rels AND (r.tenant = 'global' OR r.tenant = $tenant) "
            "RETURN a.id AS source, b.id AS target, r.rel AS rel, r.props AS props",
            {"rels": sorted(EVIDENCE_RELS), "tenant": tenant},
        )
        out = []
        for row in rows:
            props = json.loads(row["props"]) if isinstance(row.get("props"), str) else dict(row.get("props") or {})
            edge = {**props, "source": row["source"], "target": row["target"], "rel": row["rel"]}
            if not self._visible(edge.get("tenant")):
                continue
            if edge.get("encounter") != encounter:
                continue
            if row["source"] != code and row["target"] != code:
                continue
            out.append(edge)
        return out


__all__ = ["NeptuneStore", "SchemaError"]
