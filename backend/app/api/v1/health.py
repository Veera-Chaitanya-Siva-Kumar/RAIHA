from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import check_database_connectivity, get_db
from app.schemas.common import HealthResponse

router = APIRouter(tags=["Health"])


def build_health_payload(db: Session) -> tuple[int, HealthResponse]:
    settings = get_settings()
    db_ok = check_database_connectivity(db)
    payload = HealthResponse(
        status="healthy" if db_ok else "degraded",
        application="ok",
        database="connected" if db_ok else "unavailable",
        version=settings.app_version,
    )
    code = status.HTTP_200_OK if db_ok else status.HTTP_503_SERVICE_UNAVAILABLE
    return code, payload


@router.get(
    "/health",
    response_model=HealthResponse,
    responses={
        200: {"description": "Application and PostgreSQL database are healthy"},
        503: {"description": "Database connection is unavailable"},
    },
    summary="API v1 health check",
)
def v1_health(db: Session = Depends(get_db)):
    code, payload = build_health_payload(db)
    return JSONResponse(status_code=code, content=payload.model_dump())
