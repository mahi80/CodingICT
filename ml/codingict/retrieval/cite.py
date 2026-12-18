"""Citations: version metadata attached to every retrieved chunk."""
from __future__ import annotations

import hashlib

from .cubes import CUBES


def citation(chunk: dict) -> dict:
    cube_name = chunk.get("cube")
    cdef = CUBES.get(cube_name)
    return {
        "chunk_id": chunk.get("chunk_id"),
        "doc_id": chunk.get("doc_id"),
        "source": chunk.get("source"),
        "cube": cube_name,
        "owner": cdef.owner if cdef else None,
        "authority_rank": cdef.authority_rank if cdef else 0,
        "version": chunk.get("version") or (cdef.version if cdef else None),
        "effective_from": chunk.get("effective_from") or (cdef.effective_from if cdef else None),
        "effective_to": chunk.get("effective_to") or (cdef.effective_to if cdef else None),
        "edition": chunk.get("edition"),
        "tenant": chunk.get("tenant"),
        "payer": chunk.get("payer"),
        "market": chunk.get("market"),
        "product": chunk.get("product"),
        "status": chunk.get("status") or (chunk.get("metadata") or {}).get("status"),
        "superseded_by": chunk.get("superseded_by") or (chunk.get("metadata") or {}).get("superseded_by"),
        "clause": chunk.get("clause"),
        "page": chunk.get("page"),
        "license": chunk.get("license"),
        "content_sha256": hashlib.sha256(str(chunk.get("text", "")).encode("utf-8")).hexdigest(),
    }


def cite(results: list[dict]) -> list[dict]:
    """Ensure each result carries a citation block and retains its text and score."""
    out = []
    for r in results:
        item = dict(r)
        item["citation"] = citation(r)
        out.append(item)
    return out
