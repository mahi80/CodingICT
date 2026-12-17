"""openCypher adapter for Amazon Neptune (or any openCypher endpoint).

The adapter emits parameterised openCypher and delegates transport to the injected `runner(query, params)`.
A local deployment can pass a runner backed by an in-memory graph; production passes a signed HTTPS client for
the Neptune cluster chosen in the cloud decision.
"""
from __future__ import annotations

import json

from .schema import EVIDENCE_RELS, SchemaError, active_on, edition_of, normalize_node, validate_edge


class NeptuneStore:
    def __init__(self, runner):
        self._runner = runner.run if hasattr(runner, "run") else runner

    def _run(self, query: str, params: dict) -> list[dict]:
        return list(self._runner(query, params) or [])

    def upsert(self, nodes: list[dict], edges: list[dict]) -> dict:
        ns = [normalize_node(n) for n in (nodes or [])]
        es = [validate_edge(e) for e in (edges or [])]
        if ns:
            rows = [{"key": f"{n['id']}|{n.get('edition') or ''}", "id": n["id"],
                     "edition": n.get("edition") or "", "props": json.dumps(n)} for n in ns]
            self._run(
                "UNWIND $nodes AS n MERGE (x:Entity {key: n.key}) "
                "SET x.id = n.id, x.edition = n.edition, x.props = n.props",
                {"nodes": rows},
            )
        if es:
            rows = [{"key": e.get("id") or f"{e['source']}|{e['rel']}|{e['target']}|{e.get('effective_from', '')}", 
                     "source": e["source"], "target": e["target"], "rel": e["rel"], "props": json.dumps(e)} for e in es]
            self._run(
                "UNWIND $edges AS e MATCH (a:Entity {id: e.source}), (b:Entity {id: e.target}) "
                "MERGE (a)-[r:LINK {key: e.key}]->(b) SET r.rel = e.rel, r.props = e.props",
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
        if want in versions:
            return dict(versions[want]) if active_on(versions[want], as_of) else None
        if "" in versions and active_on(versions[""], as_of):
            return dict(versions[""])
        return None

    def neighbors(self, id: str, rel: str | None = None, as_of=None) -> list[dict]:
        rows = self._run(
            "MATCH (a:Entity {id: $id})-[r:LINK]-(b:Entity) WHERE ($rel IS NULL OR r.rel = $rel) "
            "RETURN b.id AS id, b.edition AS edition, b.props AS props, r.rel AS rel, r.props AS edge",
            {"id": id, "rel": rel},
        )
        grouped: dict[str, dict] = {}
        for row in rows:
            nid = row["id"]
            props = json.loads(row["props"]) if isinstance(row["props"], str) else dict(row["props"])
            edge = json.loads(row["edge"]) if isinstance(row.get("edge"), str) else dict(row.get("edge") or {})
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

    def path(self, a: str, b: str) -> list[str]:
        rows = self._run(
            "MATCH p = shortestPath((a:Entity {id: $a})-[:LINK*..15]-(b:Entity {id: $b})) "
            "RETURN [x IN nodes(p) | x.id] AS ids",
            {"a": a, "b": b},
        )
        return list(rows[0]["ids"]) if rows else []

    def evidence_for(self, encounter: str, code: str) -> list[dict]:
        rows = self._run(
            "MATCH (a:Entity)-[r:LINK]->(b:Entity) WHERE r.rel IN $rels "
            "RETURN a.id AS source, b.id AS target, r.rel AS rel, r.props AS props",
            {"rels": sorted(EVIDENCE_RELS)},
        )
        out = []
        for row in rows:
            props = json.loads(row["props"]) if isinstance(row.get("props"), str) else dict(row.get("props") or {})
            edge = {**props, "source": row["source"], "target": row["target"], "rel": row["rel"]}
            if edge.get("encounter") != encounter:
                continue
            if row["source"] != code and row["target"] != code:
                continue
            out.append(edge)
        return out


__all__ = ["NeptuneStore", "SchemaError"]
