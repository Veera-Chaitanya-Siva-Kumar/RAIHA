import uuid

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.ai_usage import AIUsageLog


class AIUsageTracker:
    """Persists sanitized AI execution telemetry without storing prompts or keys."""

    def record(
        self,
        db: Session | None,
        *,
        user_id: uuid.UUID,
        request_id: str,
        provider: str,
        model: str,
        task_type: str,
        input_tokens: int | None,
        output_tokens: int | None,
        total_tokens: int | None,
        latency_ms: float,
        status: str,
        error_code: str | None = None,
    ) -> AIUsageLog | None:
        if db is None:
            return None

        entry = AIUsageLog(
            user_id=user_id,
            request_id=request_id,
            provider=provider,
            model=model,
            task_type=task_type,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            latency_ms=round(latency_ms, 2),
            status=status,
            error_code=error_code,
        )
        db.add(entry)
        try:
            db.commit()
            db.refresh(entry)
            return entry
        except SQLAlchemyError:
            db.rollback()
            return None
