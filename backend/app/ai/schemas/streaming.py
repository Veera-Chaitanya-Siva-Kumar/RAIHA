from typing import Any, Literal

from pydantic import BaseModel, Field

from app.ai.schemas.responses import AIUsageMetrics

AIStreamEventType = Literal[
    "message_start",
    "content_delta",
    "usage",
    "message_end",
    "error",
]


class AIStreamEvent(BaseModel):
    event: AIStreamEventType
    request_id: str
    provider: str | None = None
    model: str | None = None
    delta: str | None = None
    usage: AIUsageMetrics | None = None
    finish_reason: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def to_sse(self) -> str:
        """Serialize as standard Server-Sent Event frame."""
        payload = self.model_dump_json(exclude_none=True)
        return f"event: {self.event}\ndata: {payload}\n\n"
