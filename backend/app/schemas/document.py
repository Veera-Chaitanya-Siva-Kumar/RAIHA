import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    original_filename: str
    file_type: str
    mime_type: str
    file_size: int
    owner_id: uuid.UUID
    project_id: uuid.UUID | None
    processing_status: str
    embedding_status: str = "pending"
    embedded_model: str | None = None
    embedded_dimensions: int | None = None
    embedded_at: datetime | None = None
    embedding_error_code: str | None = None
    created_at: datetime
    updated_at: datetime


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]
    total: int
    embedding_enabled: bool = False
