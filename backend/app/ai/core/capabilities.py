from enum import Enum


class AICapability(str, Enum):
    """Explicit capabilities a provider or model can declare."""

    TEXT_GENERATION = "text_generation"
    STREAMING = "streaming"
    STRUCTURED_OUTPUT = "structured_output"
    TOOL_CALLING = "tool_calling"
    SYSTEM_INSTRUCTIONS = "system_instructions"
    USAGE_REPORTING = "usage_reporting"


class TaskProfile(str, Enum):
    """Supported high-level routing profiles for RAIHA AI workloads."""

    DEFAULT_CHAT = "default_chat"
    REASONING = "reasoning"
    CODING = "coding"
    SUMMARIZATION = "summarization"
    STRUCTURED_OUTPUT = "structured_output"
