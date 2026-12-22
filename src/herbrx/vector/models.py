"""Lazy, cacheable BGE-M3 encoder and BGE-reranker-v2-m3 wrappers with CPU fallback."""

from __future__ import annotations

import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class EncodedVectors:
    """Dense (1024-d) and sparse lexical-weight vectors."""

    dense: list[float]
    sparse_indices: list[int]
    sparse_values: list[float]


class TextEncoder(Protocol):
    """Protocol for dense + sparse text encoders."""

    def encode_batch(self, texts: Sequence[str]) -> list[EncodedVectors]: ...


class PairReranker(Protocol):
    """Protocol for query-document cross-encoder rerankers."""

    def score_pairs(self, query: str, texts: Sequence[str]) -> list[float]: ...


def _token_key_to_int(key: str | int) -> int:
    if isinstance(key, int):
        return key
    if key.isdigit():
        return int(key)
    return zlib.crc32(key.encode("utf-8")) & 0x7FFFFFFF


class BgeM3Encoder:
    """Lazy-loading BAAI/bge-m3 encoder with CPU fallback."""

    def __init__(self, model_name: str = "BAAI/bge-m3", use_fp16: bool = False) -> None:
        self.model_name = model_name
        self.use_fp16 = use_fp16
        self._model: Any = None

    def _ensure_model(self) -> Any:
        if self._model is None:
            from FlagEmbedding import BGEM3FlagModel

            try:
                self._model = BGEM3FlagModel(self.model_name, use_fp16=self.use_fp16)
            except Exception:
                self._model = BGEM3FlagModel(self.model_name, use_fp16=False, device="cpu")
        return self._model

    def encode_batch(self, texts: Sequence[str]) -> list[EncodedVectors]:
        if not texts:
            return []
        model = self._ensure_model()
        out = model.encode(
            list(texts),
            return_dense=True,
            return_sparse=True,
            return_colbert_vecs=False,
        )
        dense_vecs = out["dense_vecs"]
        lexical_weights = out["lexical_weights"]

        results: list[EncodedVectors] = []
        for idx in range(len(texts)):
            dense = [float(x) for x in dense_vecs[idx]]
            weights_dict: dict[str | int, float] = lexical_weights[idx]
            merged_sparse: dict[int, float] = {}
            for tok, weight in weights_dict.items():
                w = float(weight)
                if w <= 0:
                    continue
                tid = _token_key_to_int(tok)
                merged_sparse[tid] = max(merged_sparse.get(tid, 0.0), w)
            sorted_items = sorted(merged_sparse.items())
            results.append(
                EncodedVectors(
                    dense=dense,
                    sparse_indices=[k for k, _ in sorted_items],
                    sparse_values=[v for _, v in sorted_items],
                )
            )
        return results


class BgeReranker:
    """Lazy-loading BAAI/bge-reranker-v2-m3 wrapper with CPU fallback."""

    def __init__(
        self,
        model_name: str = "BAAI/bge-reranker-v2-m3",
        use_fp16: bool = False,
    ) -> None:
        self.model_name = model_name
        self.use_fp16 = use_fp16
        self._model: Any = None

    def _ensure_model(self) -> Any:
        if self._model is None:
            from FlagEmbedding import FlagReranker

            try:
                self._model = FlagReranker(self.model_name, use_fp16=self.use_fp16)
            except Exception:
                self._model = FlagReranker(self.model_name, use_fp16=False, device="cpu")
        return self._model

    def score_pairs(self, query: str, texts: Sequence[str]) -> list[float]:
        if not texts:
            return []
        model = self._ensure_model()
        pairs = [[query, t] for t in texts]
        scores = model.compute_score(pairs, normalize=True)
        if isinstance(scores, int | float):
            return [float(scores)]
        return [float(s) for s in scores]
