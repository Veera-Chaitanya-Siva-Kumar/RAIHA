from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: Literal["healthy", "degraded"]
    application: Literal["ok"]
    database: Literal["connected", "unavailable"]
    version: str = Field(..., examples=["0.2.0"])


class ErrorResponse(BaseModel):
    detail: str


class MessageResponse(BaseModel):
    message: str
