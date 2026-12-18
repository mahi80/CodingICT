"""Retrieval service: source-authority cubes, licensed ingestion, tenant-scoped hybrid search, citations.

Also keeps the original code-graph candidate retrieval (`retrieve`, `retriever`, `Retriever`) available here.
"""
from .bm25 import BM25
from .cite import citation, cite
from .code_graph import Retriever, retrieve, retriever
from .cubes import CUBES, Cube, cube
from .ingest import Chunk, HashingEmbedder, RetrievalIndex, UnlicensedContent, chunk_text, make_embedder
from .rerank import CrossEncoderReranker, HeuristicReranker, IdentityReranker
from .search import (
    CubeRetriever,
    citation_precision,
    citation_precision_at_k,
    mrr,
    mrr_at_k,
    ndcg_at_k,
    parse_query,
    precision_at_k,
    recall_at_k,
    reciprocal_rank_fusion,
    rrf,
)
from .semantic import DEFAULT_MODEL, MissingSemanticDependency, SemanticEmbedder, SentenceTransformerEmbedder
from .service import (
    RetrievalService,
    get_retrieval_service,
    get_service,
    reset_retrieval_service,
    reset_service,
    set_retrieval_service,
    set_service,
)

__all__ = [
    "BM25", "CUBES", "Chunk", "CrossEncoderReranker", "Cube", "CubeRetriever", "DEFAULT_MODEL",
    "HashingEmbedder", "HeuristicReranker", "IdentityReranker", "MissingSemanticDependency",
    "RetrievalIndex", "RetrievalService", "Retriever", "SemanticEmbedder", "SentenceTransformerEmbedder",
    "UnlicensedContent", "chunk_text", "citation", "citation_precision", "citation_precision_at_k",
    "cite", "cube", "get_retrieval_service", "get_service", "make_embedder", "mrr", "mrr_at_k",
    "ndcg_at_k", "parse_query", "precision_at_k", "recall_at_k", "reciprocal_rank_fusion",
    "reset_retrieval_service", "reset_service", "retrieve", "retriever", "rrf",
    "set_retrieval_service", "set_service",
]
