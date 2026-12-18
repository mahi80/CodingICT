"""Licensed, provenance-preserving ingestion into a local lexical+vector index."""
from __future__ import annotations

import hashlib
import os
import re
from dataclasses import asdict, dataclass, field

import numpy as np

from .bm25 import BM25
from .cubes import CUBES
from .semantic import DEFAULT_MODEL, SentenceTransformerEmbedder

_WORD = re.compile(r"[a-z0-9]+")


class UnlicensedContent(ValueError):
    """Raised when content without a licence flag is offered to the index."""


@dataclass
class Chunk:
    doc_id: str
    chunk_id: str
    text: str
    cube: str
    source: str
    license: str
    licensed: bool
    version: str = ""
    effective_from: str | None = None
    effective_to: str | None = None
    tenant: str = "global"
    payer: str | None = None
    market: str | None = None
    product: str | None = None
    edition: str | None = None
    page: int | None = None
    clause: str | None = None
    metadata: dict = field(default_factory=dict)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def chunk_text(doc_id: str, text: str, *, cube: str, source: str, license: str, licensed: bool = True,
               tenant: str = "global", version: str = "", effective_from: str | None = None,
               effective_to: str | None = None, payer: str | None = None, market: str | None = None,
               product: str | None = None, edition: str | None = None,
               page: int | None = None, clause: str | None = None, max_chars: int = 800,
               metadata: dict | None = None) -> list[Chunk]:
    """Split a document into chunks; every chunk keeps full provenance and licence flag."""
    if cube not in CUBES:
        raise KeyError(f"unknown cube {cube!r}")
    text = str(text or "").strip()
    if not text:
        return []
    parts: list[str] = []
    buf = ""
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        while len(para) > max_chars:
            cut = para.rfind(". ", 0, max_chars)
            cut = max_chars if cut < max_chars // 2 else cut + 1
            parts.append(para[:cut].strip())
            para = para[cut:].strip()
        if not para:
            continue
        if buf and len(buf) + 2 + len(para) <= max_chars:
            buf = f"{buf}\n\n{para}"
        else:
            if buf:
                parts.append(buf)
            buf = para
    if buf:
        parts.append(buf)
    out = []
    for i, part in enumerate(parts):
        out.append(Chunk(
            doc_id=doc_id, chunk_id=f"{doc_id}#{i:03d}", text=part, cube=cube, source=source,
            license=license, licensed=licensed, version=version, effective_from=effective_from,
            effective_to=effective_to, tenant=tenant or "global", payer=payer, market=market,
            product=product, edition=edition, page=page, clause=clause,
            metadata=dict(metadata or {}),
        ))
    return out


class HashingEmbedder:
    """Deterministic hashed bag-of-words embedder; no model download and stable across runs."""

    def __init__(self, dim: int = 128):
        self.dim = dim

    def embed(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        for tok in _WORD.findall(str(text).lower()):
            h = int(hashlib.md5(tok.encode(), usedforsecurity=False).hexdigest()[:8], 16)
            v[h % self.dim] += 1.0 if (h >> 8) & 1 else -1.0
        n = float(np.linalg.norm(v))
        return v / n if n else v

    def embed_many(self, texts: list[str]) -> np.ndarray:
        return np.vstack([self.embed(t) for t in texts]) if texts else np.zeros((0, self.dim), dtype=np.float32)


def make_embedder(name: str | None = None, *, model_name: str | None = None, device: str | None = None):
    """Choose the embedding backend from an explicit name or CODINGICT_EMBEDDER (default hashing)."""
    choice = str(name or os.environ.get("CODINGICT_EMBEDDER") or "hashing").strip().lower()
    if choice in ("hashing", "hash", "md5", "baseline"):
        return HashingEmbedder()
    if choice in ("sentence", "sentence-transformer", "sentence-transformers", "semantic", "real"):
        return SentenceTransformerEmbedder(
            model_name or os.environ.get("CODINGICT_EMBEDDER_MODEL") or DEFAULT_MODEL,
            device=device,
        )
    raise ValueError(f"unknown embedder {choice!r}; use 'hashing' or 'sentence'")


class RetrievalIndex:
    def __init__(self, embedder=None, tenant: str | None = None):
        if tenant is not None and (not isinstance(tenant, str) or not tenant.strip() or tenant == "global"):
            raise ValueError("tenant-bound index needs a tenant id")
        self.embedder = embedder or make_embedder()
        self.tenant = tenant
        self.chunks: dict[str, dict] = {}
        self.vectors: dict[str, np.ndarray] = {}
        self.bm25 = BM25()

    def __len__(self) -> int:
        return len(self.chunks)

    @staticmethod
    def _as_dict(chunk) -> dict:
        return asdict(chunk) if isinstance(chunk, Chunk) else dict(chunk)

    def _validate(self, ch: dict) -> dict:
        if not ch.get("licensed") or not str(ch.get("license") or "").strip():
            raise UnlicensedContent(f"chunk {ch.get('chunk_id')} has no licence flag; not indexed")
        if ch.get("cube") not in CUBES:
            raise KeyError(f"unknown cube {ch.get('cube')!r}")
        if not str(ch.get("text") or "").strip():
            raise ValueError("chunk text is empty")
        if not ch.get("chunk_id"):
            raise ValueError("chunk needs chunk_id and doc_id")
        ch.setdefault("tenant", "global")
        ch.setdefault("metadata", {})
        if ch.get("metadata") is None:
            ch["metadata"] = {}
        meta = ch["metadata"]
        if not isinstance(meta, dict):
            raise ValueError("chunk metadata must be a dict")
        if ch.get("market") is None:
            ch["market"] = meta.get("market")
        if ch.get("product") is None:
            ch["product"] = meta.get("product")
        if ch.get("payer") is None:
            ch["payer"] = meta.get("payer")
        if self.tenant:
            c_tenant = ch.get("tenant") or "global"
            if c_tenant not in ("global", self.tenant):
                raise PermissionError(f"tenant {self.tenant!r} cannot index chunk owned by {c_tenant!r}")
            if c_tenant == "global" and CUBES[ch["cube"]].tenant_scope == "tenant":
                ch["tenant"] = self.tenant
        return ch

    def add(self, chunk) -> dict:
        ch = self._validate(self._as_dict(chunk))
        cid = ch["chunk_id"]
        self.chunks[cid] = ch
        self.vectors[cid] = self.embedder.embed(ch["text"])
        self.bm25.add(cid, ch["text"])
        return ch

    def add_document(self, doc_id: str, text: str, **kwargs) -> list[dict]:
        chunks = chunk_text(doc_id, text, **kwargs)
        # Validate the whole document before mutating: an unlicensed document adds nothing.
        if not kwargs.get("licensed", True) or not str(kwargs.get("license") or "").strip():
            if chunks:
                raise UnlicensedContent(f"document {doc_id} has no licence flag; not indexed")
        prepared = [self._validate(asdict(c)) for c in chunks]
        for ch in prepared:
            self.add(ch)
        return prepared
