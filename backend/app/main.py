import logging
import os
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.v1.health import build_health_payload
from app.api.v1.router import api_v1_router
from app.core.config import get_settings
from app.core.database import get_db
from app.github.worker import GitHubSyncWorker
from app.ingestion.jobs.worker import IngestionWorker
from app.middleware.request_context import RequestContextMiddleware
from app.schemas.common import HealthResponse

logger = logging.getLogger("raiha.app")


@asynccontextmanager
async def _app_lifespan(_app: FastAPI):
    settings = get_settings()
    worker: IngestionWorker | None = None
    worker_thread: threading.Thread | None = None
    github_worker: GitHubSyncWorker | None = None
    github_worker_thread: threading.Thread | None = None

    if settings.should_run_embedded_worker:
        worker = IngestionWorker(worker_id=f"dev-embedded-{os.getpid()}")
        worker_thread = threading.Thread(
            target=worker.run_forever,
            name="raiha-dev-ingestion-worker",
            daemon=True,
        )
        worker_thread.start()
        logger.info("Started embedded development ingestion worker (worker_id=%s)", worker.worker_id)

    if settings.should_run_embedded_github_worker:
        github_worker = GitHubSyncWorker(worker_id=f"dev-github-{os.getpid()}")
        github_worker_thread = threading.Thread(
            target=github_worker.run_forever,
            name="raiha-dev-github-sync-worker",
            daemon=True,
        )
        github_worker_thread.start()
        logger.info(
            "Started embedded development GitHub sync worker (worker_id=%s)",
            github_worker.worker_id,
        )

    try:
        yield
    finally:
        if worker is not None:
            worker.request_shutdown()
        if github_worker is not None:
            github_worker.request_shutdown()
        if worker_thread is not None and worker_thread.is_alive():
            worker_thread.join(timeout=5.0)
        if github_worker_thread is not None and github_worker_thread.is_alive():
            github_worker_thread.join(timeout=5.0)


def create_app() -> FastAPI:
    settings = get_settings()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Enterprise AI Operating System (EAIOS) Backend API — Phase 2 Foundation "
            "(Authentication, Projects, Document Management, and Health)."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=_app_lifespan,
    )

    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    @app.get(
        "/health",
        tags=["Health"],
        response_model=HealthResponse,
        responses={
            200: {"description": "Application and PostgreSQL database are healthy"},
            503: {"description": "Database connection is unavailable"},
        },
        summary="Root health check",
    )
    def root_health(db: Session = Depends(get_db)):
        code, payload = build_health_payload(db)
        return JSONResponse(status_code=code, content=payload.model_dump())

    app.include_router(api_v1_router)
    return app


app = create_app()
