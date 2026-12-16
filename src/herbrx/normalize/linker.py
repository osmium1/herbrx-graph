"""Entity linker resolving mentions to canonical HerbRx entities."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from rapidfuzz import fuzz

from herbrx.normalize.synonyms import normalize_text

LinkStatus = Literal["LINKED", "AMBIGUOUS", "UNLINKED"]


@dataclass(frozen=True)
class Candidate:
    """A candidate entity returned by EntityLinker."""

    entity_id: str
    canonical_name: str
    entity_type: str
    score: float
    method: str


@dataclass(frozen=True)
class LinkResult:
    """Result of linking a single mention."""

    mention: str
    normalized: str
    status: LinkStatus
    candidates: list[Candidate]


class EntityLinker:
    """Deterministic + fuzzy (+ optional lazy BGE-M3 embedding) entity linker."""

    def __init__(
        self,
        entities_df: pd.DataFrame,
        synonyms_df: pd.DataFrame,
        fuzzy_threshold: float = 80.0,
        embedding_model_name: str | None = None,
        embedding_threshold: float = 0.78,
        enable_embeddings: bool = False,
    ) -> None:
        self.fuzzy_threshold = fuzzy_threshold
        self.embedding_model_name = embedding_model_name
        self.embedding_threshold = embedding_threshold
        self.enable_embeddings = enable_embeddings

        self._entities: dict[str, dict[str, str]] = {
            str(row["entity_id"]): {
                "entity_id": str(row["entity_id"]),
                "entity_type": str(row["entity_type"]),
                "canonical_name": str(row["canonical_name"]),
            }
            for _, row in entities_df.iterrows()
        }

        # synonym_norm -> list[(entity_id, is_ambiguous)]
        self._exact_index: dict[str, list[tuple[str, bool]]] = {}
        for _, row in synonyms_df.iterrows():
            syn_norm = str(row["synonym_norm"])
            eid = str(row["entity_id"])
            is_amb = bool(row["is_ambiguous"])
            self._exact_index.setdefault(syn_norm, []).append((eid, is_amb))

        self._embedder: Any = None
        self._embed_load_attempted = False
        self._syn_texts: list[str] = []
        self._syn_eids: list[str] = []
        self._syn_matrix: Any = None

    @classmethod
    def from_parquet(
        cls,
        entities_path: Path = Path("data/processed/entities.parquet"),
        synonyms_path: Path = Path("data/processed/synonyms.parquet"),
        fuzzy_threshold: float = 80.0,
        embedding_model_name: str | None = None,
        enable_embeddings: bool = False,
    ) -> EntityLinker:
        """Load EntityLinker from built parquet files."""
        return cls(
            entities_df=pd.read_parquet(entities_path),
            synonyms_df=pd.read_parquet(synonyms_path),
            fuzzy_threshold=fuzzy_threshold,
            embedding_model_name=embedding_model_name,
            enable_embeddings=enable_embeddings,
        )

    def _make_candidate(self, entity_id: str, score: float, method: str) -> Candidate:
        meta = self._entities[entity_id]
        return Candidate(
            entity_id=entity_id,
            canonical_name=meta["canonical_name"],
            entity_type=meta["entity_type"],
            score=score,
            method=method,
        )

    def _matches_type(self, entity_id: str, type_hint: str | None) -> bool:
        if type_hint is None:
            return True
        meta = self._entities.get(entity_id)
        return meta is not None and meta["entity_type"] == type_hint

    def _ensure_embedder(self) -> bool:
        if self._embed_load_attempted:
            return self._embedder is not None
        self._embed_load_attempted = True
        if not self.enable_embeddings or not self.embedding_model_name:
            return False
        try:
            from sentence_transformers import SentenceTransformer

            self._embedder = SentenceTransformer(self.embedding_model_name)
            self._syn_texts = list(self._exact_index.keys())
            self._syn_eids = [self._exact_index[t][0][0] for t in self._syn_texts]
            if self._syn_texts:
                self._syn_matrix = self._embedder.encode(self._syn_texts, normalize_embeddings=True)
            return True
        except Exception:
            self._embedder = None
            return False

    def _embedding_link(self, norm: str, type_hint: str | None) -> list[Candidate]:
        if not self._ensure_embedder() or self._syn_matrix is None or not self._syn_texts:
            return []
        query_vec = self._embedder.encode([norm], normalize_embeddings=True)[0]
        sims = self._syn_matrix @ query_vec
        best_by_entity: dict[str, float] = {}
        for idx, sim in enumerate(sims):
            score = float(sim)
            if score < self.embedding_threshold:
                continue
            eid = self._syn_eids[idx]
            if not self._matches_type(eid, type_hint):
                continue
            if eid not in best_by_entity or score > best_by_entity[eid]:
                best_by_entity[eid] = score
        ranked = sorted(best_by_entity.items(), key=lambda x: x[1], reverse=True)
        return [self._make_candidate(eid, round(score, 4), "embedding") for eid, score in ranked]

    def link(self, mention: str, type_hint: str | None = None) -> LinkResult:
        """Link a surface mention to canonical entity/entities."""
        norm = normalize_text(mention)
        if not norm:
            return LinkResult(mention=mention, normalized=norm, status="UNLINKED", candidates=[])

        # 1. Exact synonym match
        exact_hits = [
            (eid, is_amb)
            for eid, is_amb in self._exact_index.get(norm, [])
            if self._matches_type(eid, type_hint)
        ]
        if exact_hits:
            unique_eids = list(dict.fromkeys(eid for eid, _ in exact_hits))
            any_ambiguous = any(is_amb for _, is_amb in exact_hits) or len(unique_eids) > 1
            if any_ambiguous:
                cands = [self._make_candidate(eid, 1.0, "exact") for eid in unique_eids]
                return LinkResult(
                    mention=mention,
                    normalized=norm,
                    status="AMBIGUOUS",
                    candidates=cands,
                )
            return LinkResult(
                mention=mention,
                normalized=norm,
                status="LINKED",
                candidates=[self._make_candidate(unique_eids[0], 1.0, "exact")],
            )

        # 2. Fuzzy match (rapidfuzz token_set_ratio)
        best_by_entity: dict[str, tuple[float, bool]] = {}
        for syn_norm, entries in self._exact_index.items():
            score = float(fuzz.token_set_ratio(norm, syn_norm))
            if score < self.fuzzy_threshold:
                continue
            for eid, is_amb in entries:
                if not self._matches_type(eid, type_hint):
                    continue
                prev = best_by_entity.get(eid)
                if prev is None or score > prev[0]:
                    best_by_entity[eid] = (score, is_amb)

        if best_by_entity:
            ranked = sorted(best_by_entity.items(), key=lambda x: x[1][0], reverse=True)
            top_score = ranked[0][1][0]
            top_tied = [eid for eid, (sc, _) in ranked if sc == top_score]
            top_ambiguous = any(is_amb for _, (sc, is_amb) in ranked if sc == top_score)

            if len(top_tied) > 1 or top_ambiguous:
                cands = [
                    self._make_candidate(eid, round(top_score / 100.0, 4), "fuzzy")
                    for eid in top_tied
                ]
                return LinkResult(
                    mention=mention,
                    normalized=norm,
                    status="AMBIGUOUS",
                    candidates=cands,
                )

            cands = [
                self._make_candidate(eid, round(sc / 100.0, 4), "fuzzy")
                for eid, (sc, _) in ranked[:5]
            ]
            return LinkResult(
                mention=mention,
                normalized=norm,
                status="LINKED",
                candidates=cands,
            )

        # 3. Optional lazy embedding fallback (BGE-M3)
        emb_cands = self._embedding_link(norm, type_hint)
        if emb_cands:
            if len(emb_cands) > 1 and emb_cands[0].score == emb_cands[1].score:
                return LinkResult(
                    mention=mention,
                    normalized=norm,
                    status="AMBIGUOUS",
                    candidates=emb_cands,
                )
            return LinkResult(
                mention=mention,
                normalized=norm,
                status="LINKED",
                candidates=emb_cands[:5],
            )

        return LinkResult(mention=mention, normalized=norm, status="UNLINKED", candidates=[])
