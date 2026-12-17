"""Retrieval service: source-authority cubes, licensed ingestion, tenant-scoped hybrid search, citations."""
from .cite import citation, cite
from .cubes import CUBES, Cube, cube
from .ingest import Chunk, HashingEmbedder, RetrievalIndex, UnlicensedContent, chunk_text
from .search import Retriever, parse_query, precision_at_k, recall_at_k

__all__ = [
    "CUBES", "Chunk", "Cube", "HashingEmbedder", "RetrievalIndex", "Retriever",
    "UnlicensedContent", "chunk_text", "citation", "cite", "cube", "parse_query",
    "precision_at_k", "recall_at_k",
]
