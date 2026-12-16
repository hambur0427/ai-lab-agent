"""Multi-query Hybrid Search (Dense + Sparse) with Reciprocal Rank Fusion."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from src.ingestion.embedder import BaseEmbedder
from src.models import RetrievedChild
from src.storage.qdrant_store import QdrantHybridStore


class HybridSearcher:
    """Executes Dense + Sparse hybrid search across one or more query formulations."""

    def __init__(
        self,
        embedder: BaseEmbedder,
        qdrant_store: QdrantHybridStore,
        dense_top_k: int = 30,
        sparse_top_k: int = 30,
        rrf_top_k: int = 25,
    ) -> None:
        self.embedder = embedder
        self.qdrant = qdrant_store
        self.dense_top_k = dense_top_k
        self.sparse_top_k = sparse_top_k
        self.rrf_top_k = rrf_top_k

    def search(
        self,
        queries: list[str],
        filters: dict[str, Any] | None = None,
    ) -> list[RetrievedChild]:
        """Run hybrid search per query and fuse multi-query rankings via RRF."""
        if not queries:
            return []

        if len(queries) == 1:
            q_emb = self.embedder.embed_query(queries[0])
            return self.qdrant.hybrid_search(
                query_embedding=q_emb,
                dense_top_k=self.dense_top_k,
                sparse_top_k=self.sparse_top_k,
                rrf_top_k=self.rrf_top_k,
                filters=filters,
            )

        # Multi-query RRF fusion (k=60 standard constant)
        rrf_k = 60
        fused_scores: dict[str, float] = defaultdict(float)
        by_id: dict[str, RetrievedChild] = {}

        embeddings = self.embedder.embed_texts(queries)
        for q_emb in embeddings:
            hits = self.qdrant.hybrid_search(
                query_embedding=q_emb,
                dense_top_k=self.dense_top_k,
                sparse_top_k=self.sparse_top_k,
                rrf_top_k=self.rrf_top_k,
                filters=filters,
            )
            for rank, item in enumerate(hits, start=1):
                fused_scores[item.child_id] += 1.0 / (rrf_k + rank)
                if item.child_id not in by_id:
                    by_id[item.child_id] = item

        ranked_ids = sorted(fused_scores, key=lambda cid: fused_scores[cid], reverse=True)
        merged: list[RetrievedChild] = []
        for cid in ranked_ids[: self.rrf_top_k]:
            child = by_id[cid]
            child.retrieval_score = fused_scores[cid]
            merged.append(child)
        return merged
