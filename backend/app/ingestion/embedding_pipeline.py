"""Stage 3C pipeline: batch chunk embeddings, Qdrant upsert, PG sync & stale cleanup."""

from __future__ import annotations

import asyncio
import concurrent.futures
import uuid
from collections.abc import Coroutine
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.embeddings import (
    EmbeddingDisabledError,
    EmbeddingService,
    EmbeddingTaskType,
    build_embedding_service,
)
from app.ai.vector_store import (
    QdrantVectorStore,
    VectorPointRecord,
    VectorStoreError,
    build_qdrant_vector_store,
)
from app.core.config import Settings, get_settings
from app.models.document import Document
from app.models.ingestion import DocumentChunk, VectorCleanupTask

_T = TypeVar("_T")


def _run_coro_sync(coro: Coroutine[object, object, _T]) -> _T:
    """Execute an async coroutine cleanly from sync worker threads or async tests."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


@dataclass(frozen=True)
class EmbeddingPipelineResult:
    indexed_count: int
    skipped_count: int
    pruned_count: int
    deferred_cleanup: bool
    status: str


class EmbeddingPipeline:
    """Generates and persists Qdrant vectors for committed DocumentChunks idempotently."""

    def __init__(
        self,
        *,
        embedding_service: EmbeddingService | None = None,
        vector_store: QdrantVectorStore | None = None,
        settings: Settings | None = None,
    ) -> None:
        active_settings = settings or get_settings()
        self.settings = active_settings
        self.embedding_service = embedding_service or build_embedding_service(
            active_settings
        )
        self.vector_store = vector_store or build_qdrant_vector_store(active_settings)

    def run(self, db: Session, document: Document) -> EmbeddingPipelineResult:
        """Index stale/unembedded chunks into Qdrant and checkpoint PG per batch."""
        if not self.embedding_service.enabled:
            raise EmbeddingDisabledError(
                "Embeddings are disabled (EMBEDDING_ENABLED=false).",
                provider=self.embedding_service.provider_id,
                model=self.embedding_service.model_id,
            )

        chunks = list(
            db.scalars(
                select(DocumentChunk)
                .where(DocumentChunk.document_id == document.id)
                .order_by(DocumentChunk.chunk_index.asc())
            ).all()
        )

        if not chunks:
            document.embedding_status = "skipped"
            document.embedding_error_code = "NO_CHUNKS"
            document.embedded_at = None
            db.flush()
            return EmbeddingPipelineResult(
                indexed_count=0,
                skipped_count=0,
                pruned_count=0,
                deferred_cleanup=False,
                status="skipped",
            )

        active_model = self.embedding_service.model_id
        active_dims = self.embedding_service.dimensions
        previous_model = document.embedded_model
        previous_dims = document.embedded_dimensions

        chunks_to_embed = [
            c
            for c in chunks
            if c.embedded_content_hash != c.content_hash
            or c.embedding_model != active_model
            or c.embedding_dimensions != active_dims
            or c.embedded_at is None
        ]
        skipped_count = len(chunks) - len(chunks_to_embed)

        # Ensure collection exists and matches model + dimensionality BEFORE any vector writes
        collection_name = self.vector_store.ensure_collection(
            model_id=active_model,
            dimensions=active_dims,
        )

        batch_size = self.embedding_service.batch_size
        indexed_count = 0

        for offset in range(0, len(chunks_to_embed), batch_size):
            batch = chunks_to_embed[offset : offset + batch_size]
            batch_result = _run_coro_sync(
                self.embedding_service.embed_texts(
                    [c.content for c in batch],
                    task_type=EmbeddingTaskType.RETRIEVAL_DOCUMENT,
                    db=db,
                    user_id=document.owner_id,
                )
            )

            points = [
                VectorPointRecord(
                    point_id=chunk.id,
                    vector=vector,
                    user_id=chunk.user_id,
                    document_id=chunk.document_id,
                    project_id=chunk.project_id,
                    chunk_index=chunk.chunk_index,
                    embedding_model=active_model,
                    embedding_dimensions=active_dims,
                    content_hash=chunk.content_hash,
                )
                for chunk, vector in zip(batch, batch_result.vectors, strict=True)
            ]

            self.vector_store.upsert_points(
                collection_name,
                points=points,
                expected_dimensions=active_dims,
            )

            # Checkpoint PostgreSQL chunk sync markers immediately after Qdrant confirms upsert
            batch_ts = datetime.now(timezone.utc)
            for chunk in batch:
                chunk.embedding_model = active_model
                chunk.embedding_dimensions = active_dims
                chunk.embedded_content_hash = chunk.content_hash
                chunk.embedded_at = batch_ts
            db.commit()
            indexed_count += len(batch)

        completed_ts = datetime.now(timezone.utc)
        document.embedding_status = "completed"
        document.embedded_model = active_model
        document.embedded_dimensions = active_dims
        document.embedded_at = completed_ts
        document.embedding_error_code = None

        # Only AFTER replacement vectors are confirmed indexed, prune obsolete Qdrant points
        current_chunk_ids = {c.id for c in chunks}
        pruned_count, deferred_cleanup = self._reconcile_obsolete_vectors(
            db,
            document=document,
            collection_name=collection_name,
            current_chunk_ids=current_chunk_ids,
            previous_model=previous_model,
            previous_dims=previous_dims,
            active_model=active_model,
            active_dims=active_dims,
        )
        db.flush()

        return EmbeddingPipelineResult(
            indexed_count=indexed_count,
            skipped_count=skipped_count,
            pruned_count=pruned_count,
            deferred_cleanup=deferred_cleanup,
            status="completed",
        )

    def _reconcile_obsolete_vectors(
        self,
        db: Session,
        *,
        document: Document,
        collection_name: str,
        current_chunk_ids: set[uuid.UUID],
        previous_model: str | None,
        previous_dims: int | None,
        active_model: str,
        active_dims: int,
    ) -> tuple[int, bool]:
        pruned_count = 0
        deferred = False

        try:
            existing_ids = self.vector_store.scroll_document_point_ids(
                collection_name,
                document_id=document.id,
                user_id=document.owner_id,
            )
            obsolete_ids = [pid for pid in existing_ids if pid not in current_chunk_ids]
            if obsolete_ids:
                try:
                    self.vector_store.delete_points_by_ids(
                        collection_name, point_ids=obsolete_ids
                    )
                    pruned_count += len(obsolete_ids)
                except VectorStoreError:
                    db.add(
                        VectorCleanupTask(
                            document_id=document.id,
                            collection_name=collection_name,
                            point_ids=[str(pid) for pid in obsolete_ids],
                            reason="stale_chunks_pruned",
                            status="pending",
                        )
                    )
                    deferred = True
        except VectorStoreError:
            db.add(
                VectorCleanupTask(
                    document_id=document.id,
                    collection_name=collection_name,
                    point_ids=None,
                    reason="stale_chunks_reconcile",
                    status="pending",
                )
            )
            deferred = True

        # If model or dimensionality changed since the last index, prune previous collection too
        if (
            previous_model
            and previous_dims
            and (previous_model != active_model or previous_dims != active_dims)
        ):
            prev_collection = self.vector_store.collection_name_for(
                previous_model, previous_dims
            )
            if prev_collection != collection_name:
                try:
                    self.vector_store.delete_by_document(
                        prev_collection,
                        document_id=document.id,
                        user_id=document.owner_id,
                    )
                except VectorStoreError:
                    db.add(
                        VectorCleanupTask(
                            document_id=document.id,
                            collection_name=prev_collection,
                            point_ids=None,
                            reason="previous_collection_cleanup",
                            status="pending",
                        )
                    )
                    deferred = True

        return pruned_count, deferred
