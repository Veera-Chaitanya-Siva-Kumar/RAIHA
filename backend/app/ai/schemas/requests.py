from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.ai.core.capabilities import TaskProfile


class AIMessage(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str = Field(..., min_length=1, max_length=100_000)
    name: str | None = Field(default=None, max_length=100)
    tool_call_id: str | None = Field(default=None, max_length=128)


class AIToolDefinition(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field(..., min_length=1, max_length=1000)
    parameters: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})


class AIStructuredOutputConfig(BaseModel):
    schema_name: str = Field(..., min_length=1, max_length=100)
    json_schema: dict[str, Any]
    strict: bool = True


class AIGenerateRequest(BaseModel):
    messages: list[AIMessage] = Field(..., min_length=1, max_length=200)
    system_instruction: str | None = Field(default=None, max_length=20_000)
    model: str | None = Field(
        default=None,
        max_length=128,
        description="Optional logical model ID from /api/v1/ai/models",
    )
    provider: str | None = Field(
        default=None,
        max_length=64,
        description="Optional explicit provider identifier (openai, gemini, anthropic, ollama)",
    )
    task_type: TaskProfile = Field(default=TaskProfile.DEFAULT_CHAT)
    temperature: float | None = Field(default=None, ge=0.0, le=2.0)
    max_output_tokens: int | None = Field(default=None, ge=1, le=65_536)
    stream: bool = False
    structured_output: AIStructuredOutputConfig | None = None
    tools: list[AIToolDefinition] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("model", "provider", mode="before")
    @classmethod
    def normalize_blank(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value
