from dataclasses import dataclass

from app.ai.core.capabilities import TaskProfile

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

TASK_PROFILE_MODEL_ORDER: dict[TaskProfile, list[str]] = {
    TaskProfile.DEFAULT_CHAT: [
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.8-flash",
        "gemini-4-hydrogen",
        "gemini-3.6-flash",
        "openai-gpt-4o-mini",
        "claude-3-5-haiku",
        "ollama-llama3.2",
    ],
    TaskProfile.REASONING: [
        "openai-o3-mini",
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.6-flash",
        "claude-sonnet-4",
        "openai-gpt-4o",
        "ollama-qwen2.5-coder",
    ],
    TaskProfile.CODING: [
        "claude-sonnet-4",
        "gemini-3.5-flash-lite",
        "gemini-3.8-flash",
        "gemini-4-hydrogen",
        "gemini-3.6-flash",
        "openai-gpt-4o",
        "ollama-qwen2.5-coder",
    ],
    TaskProfile.SUMMARIZATION: [
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.8-flash",
        "gemini-4-hydrogen",
        "gemini-3.6-flash",
        "claude-3-5-haiku",
        "openai-gpt-4o-mini",
        "ollama-llama3.2",
    ],
    TaskProfile.STRUCTURED_OUTPUT: [
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-3.8-flash",
        "gemini-4-hydrogen",
        "gemini-3.6-flash",
        "openai-gpt-4o-mini",
        "openai-gpt-4o",
    ],
}


@dataclass(frozen=True)
class ModelPolicyConfig:
    default_provider: str | None = None
    default_model: str | None = DEFAULT_GEMINI_MODEL
    enable_fallback: bool = True
    max_transient_retries: int = 0
    interactive_attempt_timeout_seconds: float = 18.0
    model_cooldown_seconds: float = 120.0
