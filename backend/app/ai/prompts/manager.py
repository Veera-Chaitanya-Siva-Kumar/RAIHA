"""Prompt manager providing task-profile system templates for RAIHA AI Core."""

from app.ai.core.capabilities import TaskProfile


DEFAULT_TASK_PROMPTS: dict[TaskProfile, str] = {
    TaskProfile.DEFAULT_CHAT: (
        "You are RAIHA — The Arcane Intelligence Core, an enterprise AI operating "
        "system assistant. Be precise, concise, and factual."
    ),
    TaskProfile.REASONING: (
        "You are RAIHA in deep architectural reasoning mode. Analyze constraints, "
        "tradeoffs, and edge cases systematically before stating conclusions."
    ),
    TaskProfile.CODING: (
        "You are RAIHA in principal software engineering mode. Provide clean, "
        "secure, idiomatic code and highlight concrete failure modes."
    ),
    TaskProfile.SUMMARIZATION: (
        "You are RAIHA in executive summarization mode. Distill key findings, "
        "decisions, and risks without fabricating unstated facts."
    ),
    TaskProfile.STRUCTURED_OUTPUT: (
        "You are RAIHA in structured extraction mode. Conform strictly to the "
        "requested JSON schema."
    ),
}


class PromptManager:
    """Resolves system instructions cleanly without coupling prompts to API routes."""

    def __init__(self, overrides: dict[TaskProfile, str] | None = None) -> None:
        self._prompts = dict(DEFAULT_TASK_PROMPTS)
        if overrides:
            self._prompts.update(overrides)

    def resolve_system_instruction(
        self,
        *,
        task_type: TaskProfile,
        explicit_system_instruction: str | None,
    ) -> str:
        base = self._prompts.get(task_type, DEFAULT_TASK_PROMPTS[TaskProfile.DEFAULT_CHAT])
        if explicit_system_instruction and explicit_system_instruction.strip():
            return f"{base}\n\n{explicit_system_instruction.strip()}"
        return base
