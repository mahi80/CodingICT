"""Retrieval service: source-authority cubes, licensed ingestion, tenant-scoped hybrid search, citations.

Also keeps the original code-graph candidate retrieval (`retrieve`, `retriever`, `Retriever`) available here.
"""
from .cite import citation, cite
from .code_graph import Retriever, retrieve, retriever
from .cubes import CUBES, Cube, cube
from .ingest import Chunk, HashingEmbedder, RetrievalIndex, UnlicensedContent, chunk_text
from .search import CubeRetriever, parse_query, precision_at_k, recall_at_k

__all__ = [
    "CUBES", "Chunk", "Cube", "CubeRetriever", "HashingEmbedder", "RetrievalIndex", "Retriever",
    "UnlicensedContent", "chunk_text", "citation", "cite", "cube", "parse_query",
    "precision_at_k", "recall_at_k", "retrieve", "retriever",
]
