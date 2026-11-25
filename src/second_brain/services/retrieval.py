"""Search over chunks: full text, vectors, their fusion, and fusion plus reranking.

The SQL is hand-written so the queries can be read as they run. Filters are applied inside
both queries, before ranking.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from second_brain.db.models import Chunk, Note
from second_brain.providers.base import Embedder
from second_brain.services.chunking import Chunk as TextChunk
from second_brain.services.chunking import embedding_text
from second_brain.services.filters import OR_TSQUERY, note_filters
from second_brain.services.query_plan import QueryPlan
from second_brain.services.rerank import Reranker

DEFAULT_K = 8
PER_NOTE_CAP = 3
# How deep each ranked list goes before fusion, and how many fused chunks are reranked.
CANDIDATES = 50
RERANK_CANDIDATES = 40
RRF_K = 60
# pgvector returns at most `ef_search` rows from an HNSW scan, 40 by default.
HNSW_EF_SEARCH = 100


class Mode(StrEnum):
    FTS = "fts"
    VECTOR = "vector"
    HYBRID = "hybrid"
    HYBRID_RERANK = "hybrid+rerank"


@dataclass(frozen=True)
class Scored:
    """A candidate chunk and whatever scores the mode computed for it."""

    chunk_id: int
    note_id: UUID
    fts_rank: float | None = None
    vector_distance: float | None = None
    fused_score: float | None = None
    rerank_score: float | None = None


@dataclass(frozen=True)
class Hit:
    note: Note
    chunk: Chunk
    scores: Scored


# An approximate index applies a filter after picking its nearest rows, so it can return
# nothing when few rows match. Unfiltered queries use the HNSW index; filtered ones compute
# every matching row's distance exactly. Deleted notes have no chunks, so the unfiltered
# query needs no join, which is what lets the index serve it.
VECTOR_UNFILTERED_SQL = """
    SELECT id AS chunk_id, note_id, embedding <=> CAST(:embedding AS vector) AS score
      FROM chunks
     ORDER BY embedding <=> CAST(:embedding AS vector)
     LIMIT :limit
"""


def vector_filtered_sql(conditions: str) -> str:
    # MATERIALIZED stops the planner from pushing the ordering down into the index.
    return f"""
        WITH matching AS MATERIALIZED (
            SELECT chunks.id, chunks.note_id, chunks.embedding
              FROM chunks JOIN notes ON notes.id = chunks.note_id
             WHERE {conditions}
        )
        SELECT id AS chunk_id, note_id, embedding <=> CAST(:embedding AS vector) AS score
          FROM matching
         ORDER BY score, id
         LIMIT :limit
    """  # noqa: S608 - constant fragments, values are bound


def fts_sql(conditions: str) -> str:
    return f"""
        SELECT chunks.id AS chunk_id, chunks.note_id, ts_rank_cd(chunks.tsv, query) AS score
          FROM chunks
          JOIN notes ON notes.id = chunks.note_id
         CROSS JOIN LATERAL {OR_TSQUERY} AS terms(query)
         WHERE chunks.tsv @@ query AND {conditions}
         ORDER BY score DESC, chunks.id
         LIMIT :limit
    """  # noqa: S608 - constant fragments, values are bound


class SearchService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        embedder: Embedder,
        reranker: Reranker,
        *,
        timezone: ZoneInfo,
    ) -> None:
        self._sessions = session_factory
        self._embedder = embedder
        self._reranker = reranker
        self._timezone = timezone

    async def search(
        self, plan: QueryPlan, mode: Mode = Mode.HYBRID_RERANK, k: int = DEFAULT_K
    ) -> list[Hit]:
        """The best `k` chunks for the plan's search text, at most three from any note."""
        if not plan.search_text:
            return []
        # Embed before opening a session: no transaction is held across the network call.
        embedding = None
        if mode is not Mode.FTS:
            embedding = await self._embedder.embed_query(plan.search_text)

        async with self._sessions() as session:
            fts: list[Scored] = []
            vector: list[Scored] = []
            if mode is not Mode.VECTOR:
                fts = await self._full_text(session, plan)
            if embedding is not None:
                vector = await self._vector(session, plan, embedding)
            if mode is Mode.FTS:
                ranked = fts
            elif mode is Mode.VECTOR:
                ranked = vector
            else:
                ranked = fuse(fts, vector)
            if mode is Mode.HYBRID_RERANK:
                ranked = ranked[:RERANK_CANDIDATES]
            else:
                ranked = cap_per_note(ranked, k)
            hits = await _load(session, ranked)

        if mode is Mode.HYBRID_RERANK:
            hits = await self._rerank(plan.search_text, hits, k)
        return hits

    async def _full_text(self, session: AsyncSession, plan: QueryPlan) -> list[Scored]:
        conditions, params = note_filters(plan, self._timezone)
        rows = await session.execute(
            text(fts_sql(conditions)),
            {**params, "search_text": plan.search_text, "limit": CANDIDATES},
        )
        return [Scored(r.chunk_id, r.note_id, fts_rank=r.score) for r in rows]

    async def _vector(
        self, session: AsyncSession, plan: QueryPlan, embedding: Sequence[float]
    ) -> list[Scored]:
        params: dict[str, Any] = {"embedding": str(list(embedding)), "limit": CANDIDATES}
        if plan.filtered:
            conditions, filter_params = note_filters(plan, self._timezone)
            sql = vector_filtered_sql(conditions)
            params.update(filter_params)
        else:
            sql = VECTOR_UNFILTERED_SQL
            await session.execute(
                text("SELECT set_config('hnsw.ef_search', :ef, true)"),
                {"ef": str(HNSW_EF_SEARCH)},
            )
        rows = await session.execute(text(sql), params)
        return [Scored(r.chunk_id, r.note_id, vector_distance=r.score) for r in rows]

    async def _rerank(self, query: str, hits: list[Hit], k: int) -> list[Hit]:
        passages = [
            embedding_text(h.chunk.title, TextChunk(h.chunk.heading_path, h.chunk.text))
            for h in hits
        ]
        scores = await self._reranker.score(query, passages)
        rescored = sorted(
            (
                replace(hit, scores=replace(hit.scores, rerank_score=score))
                for hit, score in zip(hits, scores, strict=True)
            ),
            key=lambda h: (-(h.scores.rerank_score or 0.0), h.scores.chunk_id),
        )
        kept = {s.chunk_id for s in cap_per_note([h.scores for h in rescored], k)}
        return [h for h in rescored if h.scores.chunk_id in kept]


def fuse(fts: list[Scored], vector: list[Scored]) -> list[Scored]:
    """Reciprocal Rank Fusion: each list adds 1 / (60 + position) to a chunk's score."""
    merged: dict[int, Scored] = {}
    for ranked in (fts, vector):
        for position, item in enumerate(ranked, start=1):
            seen = merged.get(item.chunk_id, Scored(item.chunk_id, item.note_id))
            merged[item.chunk_id] = replace(
                seen,
                fts_rank=item.fts_rank if item.fts_rank is not None else seen.fts_rank,
                vector_distance=(
                    item.vector_distance
                    if item.vector_distance is not None
                    else seen.vector_distance
                ),
                fused_score=(seen.fused_score or 0.0) + 1.0 / (RRF_K + position),
            )
    return sorted(merged.values(), key=lambda s: (-(s.fused_score or 0.0), s.chunk_id))


def cap_per_note(ranked: list[Scored], k: int) -> list[Scored]:
    """The first `k` of a ranked list, skipping a note's chunks beyond the cap."""
    taken: dict[UUID, int] = {}
    kept: list[Scored] = []
    for item in ranked:
        if len(kept) == k:
            break
        if taken.get(item.note_id, 0) < PER_NOTE_CAP:
            taken[item.note_id] = taken.get(item.note_id, 0) + 1
            kept.append(item)
    return kept


async def _load(session: AsyncSession, ranked: list[Scored]) -> list[Hit]:
    """Fetch the chunks and notes behind the candidates, keeping their order."""
    if not ranked:
        return []
    rows = await session.execute(
        select(Chunk, Note)
        .join(Note, Note.id == Chunk.note_id)
        .where(Chunk.id.in_([s.chunk_id for s in ranked]), Note.deleted_at.is_(None))
    )
    found = {chunk.id: (chunk, note) for chunk, note in rows}
    return [
        Hit(note=found[s.chunk_id][1], chunk=found[s.chunk_id][0], scores=s)
        for s in ranked
        if s.chunk_id in found
    ]
