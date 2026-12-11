"""Dedicated durable PostgreSQL background worker for GitHub repository synchronization."""

from __future__ import annotations

import asyncio
import logging
import signal
import socket
import threading
import time
import uuid

from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.core.database import get_session_factory
from app.github.job_manager import GitHubSyncJobManager
from app.github.sync_service import GitHubRepositorySyncService

logger = logging.getLogger("raiha.github.worker")


class GitHubSyncWorker:
    """Dedicated PostgreSQL-backed worker for GitHub Intelligence synchronization jobs."""

    def __init__(
        self,
        *,
        session_factory: sessionmaker[Session] | None = None,
        sync_service: GitHubRepositorySyncService | None = None,
        job_manager: GitHubSyncJobManager | None = None,
        settings: Settings | None = None,
        worker_id: str | None = None,
        poll_interval_seconds: float | None = None,
        lease_seconds: int | None = None,
    ) -> None:
        active_settings = settings or get_settings()
        self._explicit_settings = settings
        self.settings = active_settings
        self.session_factory = session_factory or get_session_factory()
        self.job_manager = job_manager or GitHubSyncJobManager()
        self.sync_service = sync_service or GitHubRepositorySyncService(
            job_manager=self.job_manager,
            settings=active_settings,
        )
        self.worker_id = worker_id or f"ghsync-{socket.gethostname()}-{uuid.uuid4().hex[:8]}"
        self.poll_interval = (
            poll_interval_seconds
            if poll_interval_seconds is not None
            else active_settings.github_sync_worker_poll_interval_seconds
        )
        self.lease_seconds = (
            lease_seconds
            if lease_seconds is not None
            else active_settings.github_sync_lease_seconds
        )
        self._stop_event = threading.Event()

    def request_shutdown(self) -> None:
        """Stop claiming new jobs and shut down cleanly after active job returns."""
        self._stop_event.set()

    @property
    def should_stop(self) -> bool:
        return self._stop_event.is_set()

    def run_once(self) -> bool:
        """Recover expired leases, atomically claim one queued sync job, and run it."""
        if self.should_stop:
            return False

        with self.session_factory() as db:
            self.job_manager.recover_expired_jobs(db)
            claimed = self.job_manager.claim_next_job(
                db,
                worker_id=self.worker_id,
                lease_seconds=self.lease_seconds,
            )

        if claimed is None:
            return False

        job_id = claimed.id
        stop_heartbeat = threading.Event()
        heartbeat_interval = max(1.0, self.lease_seconds / 3.0)

        def _heartbeat_loop() -> None:
            while not stop_heartbeat.wait(heartbeat_interval):
                try:
                    with self.session_factory() as hb_db:
                        self.job_manager.renew_lease(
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
            asyncio.run(
                self.sync_service.execute_claimed_job(
                    session_factory=self.session_factory,
                    job_id=job_id,
                    worker_id=self.worker_id,
                )
            )
        finally:
            stop_heartbeat.set()
            hb_thread.join(timeout=2.0)

        return True

    def run_forever(self) -> None:
        logger.info("RAIHA GitHub Sync Worker started (worker_id=%s)", self.worker_id)
        while not self.should_stop:
            try:
                processed = self.run_once()
            except Exception as exc:
                logger.warning(
                    "GitHub sync worker iteration error: %s",
                    type(exc).__name__,
                )
                processed = False

            if not processed:
                self._stop_event.wait(self.poll_interval)
            else:
                time.sleep(0.01)

        logger.info("RAIHA GitHub Sync Worker shut down cleanly (worker_id=%s)", self.worker_id)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    worker = GitHubSyncWorker()

    def _handle_signal(_signum, _frame) -> None:
        logger.info("Shutdown signal received; stopping GitHub sync worker cleanly...")
        worker.request_shutdown()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _handle_signal)

    worker.run_forever()


if __name__ == "__main__":
    main()
