"""Hybrid Dense + Sparse embedders (local BGE-M3 or GB10 OpenAI-compatible endpoint)."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from typing import Protocol

from openai import OpenAI

from src.config import Settings
from src.models import EmbeddingOutput

_EN_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9_\-\.]*")
_CJK_SEQ_RE = re.compile(r"[\u4e00-\u9fff]+")
_SPARSE_BUCKETS = 262_144


def compute_lexical_sparse_vector(text: str) -> tuple[list[int], list[float]]:
    """Build a pure-Python hashed sparse vector (English words + CJK unigrams/bigrams)."""
    lowered = text.lower()
    terms: list[str] = _EN_TOKEN_RE.findall(lowered)
    for seq in _CJK_SEQ_RE.findall(lowered):
        terms.extend(list(seq))
        if len(seq) >= 2:
            terms.extend(seq[i : i + 2] for i in range(len(seq) - 1))

    if not terms:
        return [], []

    counts = Counter(terms)
    bucket_weights: dict[int, float] = {}
    for term, tf in counts.items():
        digest = hashlib.blake2b(term.encode("utf-8"), digest_size=4).digest()
        idx = int.from_bytes(digest, "little") % _SPARSE_BUCKETS
        weight = 1.0 + math.log(tf)
        bucket_weights[idx] = bucket_weights.get(idx, 0.0) + weight

    sorted_items = sorted(bucket_weights.items())
    return [i for i, _ in sorted_items], [float(w) for _, w in sorted_items]


class BaseEmbedder(Protocol):
    def embed_texts(self, texts: list[str]) -> list[EmbeddingOutput]: ...
    def embed_query(self, query: str) -> EmbeddingOutput: ...


class BGEM3Embedder:
    """Wraps BAAI/bge-m3 via FlagEmbedding for hybrid Dense + Sparse retrieval."""

    def __init__(
        self,
        model_name: str = "BAAI/bge-m3",
        use_fp16: bool = True,
        device: str | None = None,
        batch_size: int = 16,
        max_length: int = 2048,
    ) -> None:
        self.model_name = model_name
        self.use_fp16 = use_fp16
        self.device = device
        self.batch_size = batch_size
        self.max_length = max_length
        self._model = None

    def _load_model(self):
        if self._model is not None:
            return self._model

        from FlagEmbedding import BGEM3FlagModel

        kwargs = {"use_fp16": self.use_fp16}
        if self.device:
            kwargs["device"] = self.device
        self._model = BGEM3FlagModel(self.model_name, **kwargs)
        return self._model

    def embed_texts(self, texts: list[str]) -> list[EmbeddingOutput]:
        if not texts:
            return []

        model = self._load_model()
        encoded = model.encode(
            texts,
            batch_size=self.batch_size,
            max_length=self.max_length,
            return_dense=True,
            return_sparse=True,
            return_colbert_vecs=False,
        )

        dense_vecs = encoded["dense_vecs"]
        lexical_weights = encoded["lexical_weights"]

        outputs: list[EmbeddingOutput] = []
        for dense_vec, lex_dict in zip(dense_vecs, lexical_weights, strict=True):
            indices: list[int] = []
            values: list[float] = []
            for token_id, weight in lex_dict.items():
                w = float(weight)
                if w > 0.0:
                    indices.append(int(token_id))
                    values.append(w)

            outputs.append(
                EmbeddingOutput(
                    dense=[float(x) for x in dense_vec.tolist()],
                    sparse_indices=indices,
                    sparse_values=values,
                )
            )
        return outputs

    def embed_query(self, query: str) -> EmbeddingOutput:
        return self.embed_texts([query])[0]


class OpenAICompatEmbedder:
    """Calls GB10 Open WebUI / Ollama / vLLM embeddings API + computes lexical sparse vectors."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model_name: str = "embeddinggemma:300m",
        batch_size: int = 16,
    ) -> None:
        self.model_name = model_name
        self.batch_size = batch_size
        self.client = OpenAI(
            base_url=base_url.rstrip("/"),
            api_key=api_key or "not-needed",
        )

    def embed_texts(self, texts: list[str]) -> list[EmbeddingOutput]:
        if not texts:
            return []

        outputs: list[EmbeddingOutput] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i : i + self.batch_size]
            resp = self.client.embeddings.create(model=self.model_name, input=batch)
            for text, item in zip(batch, resp.data, strict=True):
                s_idx, s_val = compute_lexical_sparse_vector(text)
                outputs.append(
                    EmbeddingOutput(
                        dense=[float(x) for x in item.embedding],
                        sparse_indices=s_idx,
                        sparse_values=s_val,
                    )
                )
        return outputs

    def embed_query(self, query: str) -> EmbeddingOutput:
        return self.embed_texts([query])[0]


def build_embedder(config: Settings) -> BaseEmbedder:
    """Instantiate the configured Dense + Sparse embedder."""
    if config.embedding_backend == "openai_compat":
        return OpenAICompatEmbedder(
            base_url=config.llm_base_url,
            api_key=config.llm_api_key,
            model_name=config.embedding_model,
            batch_size=config.embedding_batch_size,
        )
    return BGEM3Embedder(
        model_name=config.embedding_model,
        use_fp16=config.use_fp16,
        device=config.device,
        batch_size=config.embedding_batch_size,
        max_length=config.embedding_max_length,
    )
