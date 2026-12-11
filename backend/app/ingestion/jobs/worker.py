import logging
import signal
import socket
import threading
import time
import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, sessionmaker

from app.ai.vector_store import QdrantVectorStore, build_qdrant_vector_store
from app.core.config import Settings, get_settings
from app.core.database import get_session_factory
from app.ingestion.embedding_pipeline import EmbeddingPipeline
from app.ingestion.jobs.cleanup import VectorCleanupManager
from app.ingestion.jobs.manager import ProcessingJobManager
from app.models.ingestion import VectorCleanupTask
from app.services.storage_service import StorageBackend

logger = logging.getLogger("raiha.ingestion.worker")


class IngestionWorker:
    """Durable PostgreSQL-backed background worker for Document Intelligence."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session] | None = None,
        storage: StorageBackend | None = None,
        embedding_pipeline: EmbeddingPipeline | None = None,
        vector_store: QdrantVectorStore | None = None,
        settings: Settings | None = None,
        worker_id: str | None = None,
        poll_interval_seconds: float | None = None,
        lease_seconds: int | None = None,
    ) -> None:
        active_settings = settings or get_settings()
        self._explicit_settings = settings
        self.settings = active_settings
        self.session_factory = session_factory or get_session_factory()
        self.storage = storage
        self.embedding_pipeline = embedding_pipeline
        self.vector_store = vector_store
        self.worker_id = worker_id or f"{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self.poll_interval = (
            poll_interval_seconds
            if poll_interval_seconds is not None
            else active_settings.ingestion_worker_poll_interval_seconds
        )
        self.lease_seconds = (
            lease_seconds
            if lease_seconds is not None
            else active_settings.ingestion_job_lease_seconds
        )
        self.manager = ProcessingJobManager()
        self.cleanup_manager = VectorCleanupManager()
        self._stop_event = threading.Event()

    def request_shutdown(self) -> None:
        """Signal the worker loop to exit cleanly after the active job finishes."""
        self._stop_event.set()

    @property
    def should_stop(self) -> bool:
        return self._stop_event.is_set()

    def _active_settings(self) -> Settings:
        return self._explicit_settings or get_settings()

    def _process_pending_vector_cleanup(self, db: Session) -> int:
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        has_due = db.scalar(
            select(VectorCleanupTask.id)
            .where(
                VectorCleanupTask.status == "pending",
                or_(
                    VectorCleanupTask.next_retry_at.is_(None),
                    VectorCleanupTask.next_retry_at <= now,
                ),
            )
            .limit(1)
        )
        if has_due is None:
            return 0
        active_store = self.vector_store or build_qdrant_vector_store(
            self._active_settings()
        )
        return self.cleanup_manager.process_due_tasks(db, vector_store=active_store)

    def run_once(self) -> bool:
        """Process due vector cleanup tasks, recover leases, claim one job, and run it."""
        with self.session_factory() as db:
            cleaned = self._process_pending_vector_cleanup(db)
            self.manager.recover_expired_jobs(db)
            claimed = self.manager.claim_next_job(
                db,
                worker_id=self.worker_id,
                lease_seconds=self.lease_seconds,
            )

        if claimed is None:
            return cleaned > 0

        job_id = claimed.id
        stop_heartbeat = threading.Event()
        heartbeat_interval = max(1.0, self.lease_seconds / 3.0)

        def _heartbeat_loop() -> None:
            while not stop_heartbeat.wait(heartbeat_interval):
                try:
                    with self.session_factory() as hb_db:
                        self.manager.renew_lease(
                            hb_db,
                            job_id=job_id,
                            worker_id=self.worker_id,
                            lease_seconds=self.lease_seconds,
                        )
                except Exception:
                    pass

        hb_thread = threading.Thread(target=_heartbeat_loop, daemon=True)
        hb_thread.start()
        try:
            with self.session_factory() as proc_db:
                self.manager.process_claimed_job(
                    proc_db,
                    job_id,
                    worker_id=self.worker_id,
                    storage=self.storage,
                    embedding_pipeline=self.embedding_pipeline,
                    vector_store=self.vector_store,
                    settings=self._active_settings(),
                )
        finally:
            stop_heartbeat.set()
            hb_thread.join(timeout=2.0)

        return True

    def run_forever(self) -> None:
        logger.info("RAIHA Ingestion Worker started (worker_id=%s)", self.worker_id)
        while not self.should_stop:
            try:
                processed = self.run_once()
            except Exception as exc:
                logger.warning("Worker iteration encountered error: %s", type(exc).__name__)
                processed = False

            if not processed:
                self._stop_event.wait(self.poll_interval)
            else:
                time.sleep(0.01)

        logger.info("RAIHA Ingestion Worker shut down cleanly (worker_id=%s)", self.worker_id)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    worker = IngestionWorker()

    def _handle_signal(_signum, _frame) -> None:
        logger.info("Shutdown signal received; finishing active job...")
        worker.request_shutdown()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _handle_signal)

    worker.run_forever()


if __name__ == "__main__":
    main()
