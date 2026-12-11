# RAIHA AI Core — Multi-Provider Foundation

Provider-independent LLM infrastructure for **RAIHA — The Arcane Intelligence Core**.

## Architecture

- **Core (`app/ai/core/`):** Unified `LLMProviderInterface`, `AICapability` / `TaskProfile` enums, `ProviderRegistry`, `ModelRegistry`, `ModelRouter`, `ModelPolicyConfig`, `AIRuntime`, `InMemoryAIRateLimiter`, and typed exceptions (`AICoreError`).
- **Providers (`app/ai/providers/`):**
  - `openai_provider.py` — Official `openai` SDK (`AsyncOpenAI`)
  - `gemini_provider.py` — Official `google-genai` SDK (`Client.aio`)
  - `anthropic_provider.py` — Official `anthropic` SDK (`AsyncAnthropic`)
  - `ollama_provider.py` — Optional local Ollama HTTP adapter (`httpx.AsyncClient`)
- **Schemas (`app/ai/schemas/`):** Provider-independent `AIGenerateRequest`, `AIGenerateResponse`, `AIStreamEvent`, and safe metadata responses.
- **Prompts (`app/ai/prompts/`):** `PromptManager` resolving task-profile base instructions and explicit system instructions.
- **Usage (`app/ai/usage/` & `app/models/ai_usage.py`):** PostgreSQL `ai_usage_logs` recording `user_id`, `request_id`, `provider`, `model`, `task_type`, token counts, latency, and status without storing secrets or prompts.

## Supported Capabilities by Provider

| Provider | Text | Streaming (SSE) | Structured Output | Tool Calling | System Instructions | Usage Reporting |
|---|---|---|---|---|---|---|
| OpenAI | Yes | Yes | Yes | Yes | Yes | Yes |
| Google Gemini | Yes | Yes | Yes | Yes | Yes | Yes |
| Anthropic Claude | Yes | Yes | No | Yes | Yes | Yes |
| Ollama (Local) | Yes | Yes | No | No | Yes | Yes |

## Configuration (Server-Side Only)

Set in `backend/.env` (never expose to `NEXT_PUBLIC_*`):

- `OPENAI_API_KEY`, `GEMINI_API_KEY`, `ANTHROPIC_API_KEY`
- `OLLAMA_ENABLED` (`false` by default), `OLLAMA_BASE_URL` (`http://127.0.0.1:11434`)
- `AI_DEFAULT_PROVIDER`, `AI_DEFAULT_MODEL` (`gemini-3.8-flash` by default; `gemini-4-hydrogen`, `gemini-3.6-flash`, `gemini-2.5-flash`, `gemini-2.5-pro` also registered)
- `AI_ENABLE_FALLBACK` (`true` by default)
- `AI_REQUEST_TIMEOUT_SECONDS` (`60`)
- `AI_MAX_TRANSIENT_RETRIES` (`1`)
- `AI_RATE_LIMIT_REQUESTS_PER_MINUTE` (`60`)

## Routing & Fallback Rules

- Explicit `model` or `provider` requests never silently switch to another provider.
- Profile routing (`default_chat`, `reasoning`, `coding`, `summarization`, `structured_output`) selects the highest-priority configured eligible model.
- Permanent errors (`ProviderAuthenticationError`, `InvalidAIRequestError`, `UnsupportedCapabilityError`, `ModelNotFoundError`, `ModelDisabledError`) are never retried or fallen back.
- Transient errors (`ProviderUnavailableError`, `ProviderTimeoutError`, `ProviderRateLimitError`) retry up to `AI_MAX_TRANSIENT_RETRIES` and fall back only for unpinned task-profile routing when `AI_ENABLE_FALLBACK=true`.

## SSE Streaming Events

`POST /api/v1/ai/generate/stream` emits `text/event-stream` frames:

- `message_start`
- `content_delta`
- `usage`
- `message_end`
- `error`

## Current Limitations

- External live provider calls require valid server-side API keys or a running Ollama instance.
- Rate limiting uses an in-memory per-process sliding window (`InMemoryAIRateLimiter`); replace with Redis for multi-worker horizontal scaling.
- RAG, Qdrant vector storage, embeddings, and LangGraph multi-agent orchestration belong to subsequent Phase 3 milestones.
