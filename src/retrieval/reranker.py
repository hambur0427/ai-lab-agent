"""Rerankers: local Cross-Encoder (BAAI/bge-reranker-v2-m3) or lightweight lexical-hybrid."""

from __future__ import annotations

import re
from typing import Protocol

from src.config import Settings
from src.models import RetrievedChild

_EN_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_\-\.]*")
_CJK_SEQ_RE = re.compile(r"[\u4e00-\u9fff]+")


def _extract_terms(text: str) -> set[str]:
    lowered = text.lower()
    terms: set[str] = set(_EN_TOKEN_RE.findall(lowered))
    for seq in _CJK_SEQ_RE.findall(lowered):
        if len(seq) == 1:
            terms.add(seq)
        else:
            for i in range(len(seq) - 1):
                terms.add(seq[i : i + 2])
    return terms


class BaseReranker(Protocol):
    def rerank(
        self,
        query: str,
        candidates: list[RetrievedChild],
        top_k: int = 6,
        score_threshold: float = 0.25,
    ) -> tuple[list[RetrievedChild], list[RetrievedChild]]: ...


class BGEReranker:
    """Scores (query, candidate_chunk) pairs with Cross-Encoder and filters below threshold."""

    def __init__(
        self,
        model_name: str = "BAAI/bge-reranker-v2-m3",
        use_fp16: bool = True,
        device: str | None = None,
    ) -> None:
        self.model_name = model_name
        self.use_fp16 = use_fp16
        self.device = device
        self._model = None

    def _load_model(self):
        if self._model is not None:
            return self._model

        from FlagEmbedding import FlagReranker

        kwargs = {"use_fp16": self.use_fp16}
        if self.device:
            kwargs["device"] = self.device
        self._model = FlagReranker(self.model_name, **kwargs)
        return self._model

    def rerank(
        self,
        query: str,
        candidates: list[RetrievedChild],
        top_k: int = 6,
        score_threshold: float = 0.25,
    ) -> tuple[list[RetrievedChild], list[RetrievedChild]]:
        if not candidates:
            return [], []

        model = self._load_model()
        pairs = [[query, c.contextual_text] for c in candidates]
        raw_scores = model.compute_score(pairs, normalize=True)

        if isinstance(raw_scores, (int, float)):
            scores = [float(raw_scores)]
        else:
            scores = [float(s) for s in raw_scores]

        for candidate, score in zip(candidates, scores, strict=True):
            candidate.rerank_score = score

        sorted_all = sorted(
            candidates,
            key=lambda c: c.rerank_score if c.rerank_score is not None else -1.0,
            reverse=True,
        )
        passed = [
            c
            for c in sorted_all
            if (c.rerank_score is not None and c.rerank_score >= score_threshold)
        ][:top_k]
        return passed, sorted_all


class LexicalHybridReranker:
    """Zero-PyTorch reranker combining normalized RRF rank score and query term coverage."""

    def rerank(
        self,
        query: str,
        candidates: list[RetrievedChild],
        top_k: int = 6,
        score_threshold: float = 0.25,
    ) -> tuple[list[RetrievedChild], list[RetrievedChild]]:
        if not candidates:
            return [], []

        q_terms = _extract_terms(query)
        max_rrf = max((c.retrieval_score for c in candidates), default=1.0) or 1.0

        for c in candidates:
            rrf_norm = c.retrieval_score / max_rrf
            if q_terms:
                doc_terms = _extract_terms(c.contextual_text)
                coverage = len(q_terms & doc_terms) / len(q_terms)
            else:
                coverage = 0.0
            c.rerank_score = round(0.65 * rrf_norm + 0.35 * coverage, 4)

        sorted_all = sorted(
            candidates,
            key=lambda c: c.rerank_score if c.rerank_score is not None else -1.0,
            reverse=True,
        )
        passed = [
            c
            for c in sorted_all
            if (c.rerank_score is not None and c.rerank_score >= score_threshold)
        ][:top_k]
        return passed, sorted_all


def build_reranker(config: Settings) -> BaseReranker:
    """Instantiate the configured reranker."""
    if config.reranker_backend == "lexical_hybrid":
        return LexicalHybridReranker()
    return BGEReranker(
        model_name=config.reranker_model,
        use_fp16=config.use_fp16,
        device=config.device,
    )
