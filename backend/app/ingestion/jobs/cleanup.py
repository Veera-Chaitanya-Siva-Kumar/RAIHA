"""Durable, retryable Qdrant cleanup & reconciliation via vector_cleanup_tasks."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.ai.vector_store import QdrantVectorStore, VectorStoreError
from app.models.ingestion import DocumentChunk, VectorCleanupTask


class VectorCleanupManager:
    """Processes durable VectorCleanupTask rows safely using SKIP LOCKED."""

    @staticmethod
    def enqueue_document_deletion_cleanup(
        db: Session,
        *,
        document_id: uuid.UUID,
        commit: bool = False,
    ) -> VectorCleanupTask:
        task = VectorCleanupTask(
            document_id=document_id,
            collection_name=None,
            point_ids=None,
            reason="document_deleted",
            status="pending",
        )
        db.add(task)
        if commit:
            db.commit()
            db.refresh(task)
        else:
            db.flush()
        return task

    def process_cleanup_task(
        self,
        db: Session,
        task: VectorCleanupTask,
        *,
        vector_store: QdrantVectorStore,
    ) -> bool:
        now = datetime.now(timezone.utc)
        try:
            if task.reason in {"document_deleted", "previous_collection_cleanup"}:
                if task.collection_name:
                    vector_store.delete_by_document(
                        task.collection_name,
                        document_id=task.document_id,
                    )
                else:
                    vector_store.delete_document_across_collections(
                        document_id=task.document_id,
                    )
            elif task.reason == "stale_chunks_pruned" and task.collection_name:
                current_ids = set(
                    db.scalars(
                        select(DocumentChunk.id).where(
                            DocumentChunk.document_id == task.document_id
                        )
                    ).all()
                )
                target_ids = [
                    uuid.UUID(str(pid))
                    for pid in (task.point_ids or [])
                    if uuid.UUID(str(pid)) not in current_ids
                ]
                if target_ids:
                    vector_store.delete_points_by_ids(
                        task.collection_name, point_ids=target_ids
                    )
            elif task.reason == "stale_chunks_reconcile" and task.collection_name:
                current_ids = set(
                    db.scalars(
                        select(DocumentChunk.id).where(
                            DocumentChunk.document_id == task.document_id
                        )
                    ).all()
                )
                qdrant_ids = vector_store.scroll_document_point_ids(
                    task.collection_name,
                    document_id=task.document_id,
                )
                obsolete = [pid for pid in qdrant_ids if pid not in current_ids]
                if obsolete:
                    vector_store.delete_points_by_ids(
                        task.collection_name, point_ids=obsolete
                    )
            else:
                vector_store.delete_document_across_collections(
                    document_id=task.document_id
                )

            task.status = "completed"
            task.completed_at = now
            task.last_error = None
            db.commit()
            return True

        except VectorStoreError as exc:
            task.attempt_count += 1
            task.last_error = exc.message[:500]
            if task.attempt_count < task.max_attempts:
                backoff = min(600, 2 ** max(1, task.attempt_count))
                task.status = "pending"
                task.next_retry_at = now + timedelta(seconds=backoff)
            else:
                task.status = "failed"
                task.completed_at = now
            db.commit()
            return False

    def process_due_tasks(
        self,
        db: Session,
        *,
        vector_store: QdrantVectorStore,
        limit: int = 10,
    ) -> int:
        now = datetime.now(timezone.utc)
        due_tasks = list(
            db.scalars(
                select(VectorCleanupTask)
                .where(
                    VectorCleanupTask.status == "pending",
                    or_(
                        VectorCleanupTask.next_retry_at.is_(None),
                        VectorCleanupTask.next_retry_at <= now,
                    ),
                )
                .order_by(VectorCleanupTask.created_at.asc())
                .limit(limit)
                .with_for_update(skip_locked=True)
            ).all()
        )
        processed = 0
        for task in due_tasks:
            self.process_cleanup_task(db, task, vector_store=vector_store)
            processed += 1
        return processed
