"""Controlled, allow-listed internal and external tools for RAIHA Agents."""

from __future__ import annotations

import asyncio
import html
import ipaddress
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
import lxml.html
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.core.exceptions import AICoreError
from app.ai.embeddings import (
    EmbeddingConfigurationError,
    EmbeddingDisabledError,
    EmbeddingProviderNotConfiguredError,
)
from app.ai.rag import RAGAnswerRequest, RAGMalformedOutputError, RAGQueryRequest, RAGService
from app.ai.schemas.requests import AIMessage, AIToolDefinition
from app.ai.search import (
    SemanticSearchRequest,
    SemanticSearchService,
    build_semantic_search_service,
)
from app.ai.vector_store import VectorStoreError
from app.core.config import Settings, get_settings
from app.models.agent import AgentMessage
from app.models.document import Document
from app.models.project import Project
from app.models.user import User

REGISTERED_AGENT_TOOLS: frozenset[str] = frozenset(
    {
        "document_rag",
        "semantic_search",
        "project_context",
        "current_datetime",
        "web_search",
    }
)

_SECRET_PATTERN = re.compile(
    r"(AIza[0-9A-Za-z\-_]{16,}|sk-[0-9A-Za-z\-_]{16,}|tvly-[0-9A-Za-z\-_]{12,}|"
    r"ghp_[0-9A-Za-z]{16,}|Bearer\s+[0-9A-Za-z\-_.]{16,})"
)

_DATETIME_INTENT_RE = re.compile(
    r"\b(current\s+(?:date|time|day|year|month|week)|what\s+(?:date|time|day)\s+is\s+it|"
    r"today'?s\s+date|right\s+now|time\s+in\s+[a-z_/]+|date\s+today|local\s+time)\b",
    re.IGNORECASE,
)

_WEB_SEARCH_INTENT_RE = re.compile(
    r"\b(search\s+(?:the\s+)?(?:web|internet|online)|look\s+up|latest\s+(?:news|version|release|updates)|"
    r"recent\s+(?:news|release|changes|events)|what\s+is\s+the\s+latest|current\s+events|"
    r"online\s+sources?|external\s+sources?)\b",
    re.IGNORECASE,
)

_WEB_FRESHNESS_RE = re.compile(
    r"\b(latest|recent|news|202[4-9]|203\d|current|price|weather|stock|version|release|"
    r"who won|happened|update|updated|online|internet|search)\b",
    re.IGNORECASE,
)

_DOCUMENT_INTENT_RE = re.compile(
    r"\b(doc|docs|document|documents|file|files|pdf|docx|txt|spec|specification|uploaded|"
    r"knowledge\s+base|project|project\s+docs?|according\s+to|cite|citation|citations|"
    r"source|sources|chunk|summarize\s+the|in\s+our\s+repo)\b",
    re.IGNORECASE,
)


def should_skip_tool_planning(
    content: str,
    *,
    enabled_tools: list[str],
    effective_project: Any | None,
    effective_document_id: Any | None,
    allow_web_search: bool = True,
) -> bool:
    """Return True when direct progressive streaming can safely bypass blocking tool planning."""
    if not enabled_tools:
        return True
    if effective_project is not None or effective_document_id is not None:
        return False
    if _DATETIME_INTENT_RE.search(content):
        return False
    if _WEB_SEARCH_INTENT_RE.search(content) or _DOCUMENT_INTENT_RE.search(content):
        return False
    if allow_web_search and _WEB_FRESHNESS_RE.search(content):
        return False
    return True


def sanitize_tool_text(value: str | None, fallback: str = "") -> str:
    """Redact credential-like substrings from tool output and error messages."""
    if not value:
        return fallback
    cleaned = _SECRET_PATTERN.sub("[REDACTED]", value).strip()
    return cleaned or fallback


def _is_safe_public_web_url(raw_url: str) -> str | None:
    """Validate URL scheme/host so internal loopback/private/script URLs are never returned."""
    if not raw_url:
        return None
    candidate = raw_url.strip()
    if candidate.startswith("//duckduckgo.com/l/") or "duckduckgo.com/l/?" in candidate:
        parsed_ddg = urlparse(candidate if "://" in candidate else f"https:{candidate}")
        uddg = parse_qs(parsed_ddg.query).get("uddg", [])
        if uddg:
            candidate = unquote(uddg[0]).strip()

    parsed = urlparse(candidate)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None

    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "127.0.0.1", "0.0.0.0", "::1"}:
        return None
    try:
        ip_obj = ipaddress.ip_address(host)
        if (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_reserved
            or ip_obj.is_multicast
        ):
            return None
    except ValueError:
        pass
    return candidate


def _format_utc_offset(dt: datetime) -> str:
    offset = dt.utcoffset()
    if offset is None:
        return "+00:00"
    total_seconds = int(offset.total_seconds())
    sign = "+" if total_seconds >= 0 else "-"
    total_seconds = abs(total_seconds)
    hours, rem = divmod(total_seconds, 3600)
    minutes = rem // 60
    return f"{sign}{hours:02d}:{minutes:02d}"


class CurrentDateTimeArgs(BaseModel):
    timezone: str | None = Field(default=None, max_length=64)

    @field_validator("timezone", mode="before")
    @classmethod
    def clean_timezone(cls, value: object) -> object:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed if trimmed else None
        return value


class WebSearchArgs(BaseModel):
    query: str = Field(..., min_length=1, max_length=300)
    max_results: int = Field(default=5, ge=1, le=8)

    @field_validator("query")
    @classmethod
    def require_query(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Search query cannot be empty.")
        return cleaned


class DocumentSearchArgs(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)
    limit: int = Field(default=5, ge=1, le=10)

    @field_validator("query")
    @classmethod
    def require_query(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Document query cannot be empty.")
        return cleaned


class EmptyToolArgs(BaseModel):
    pass


@dataclass
class ToolExecutionBundle:
    """Aggregated safe results emitted by one or more allow-listed tools."""

    tools_used: list[str] = field(default_factory=list)
    tool_trace: list[dict[str, Any]] = field(default_factory=list)
    internal_citations: list[dict[str, Any]] = field(default_factory=list)
    web_sources: list[dict[str, Any]] = field(default_factory=list)
    used_rag: bool = False
    grounding_status: str | None = None
    context_sections: list[str] = field(default_factory=list)

    def mark_used(self, tool_name: str) -> None:
        if tool_name not in self.tools_used:
            self.tools_used.append(tool_name)


def validate_timezone_name(tz_name: str | None, *, default_tz: str = "Asia/Kolkata") -> str:
    candidate = (tz_name or default_tz).strip() or default_tz
    try:
        ZoneInfo(candidate)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"Unsupported IANA timezone '{candidate}'.") from exc
    return candidate


def execute_current_datetime_tool(
    arguments: dict[str, Any] | None = None,
    *,
    default_timezone: str = "Asia/Kolkata",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return structured current date, time, timezone, and UTC offset."""
    started = time.perf_counter()
    try:
        parsed_args = CurrentDateTimeArgs.model_validate(arguments or {})
        effective_tz = validate_timezone_name(
            parsed_args.timezone,
            default_tz=default_timezone,
        )
    except (ValidationError, ValueError) as exc:
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        detail = sanitize_tool_text(str(exc), "Invalid timezone argument.")
        return (
            {"status": "error", "error": detail},
            {
                "tool": "current_datetime",
                "status": "error",
                "detail": detail,
                "duration_ms": duration_ms,
            },
        )

    now_dt = datetime.now(ZoneInfo(effective_tz))
    utc_offset = _format_utc_offset(now_dt)
    payload = {
        "status": "completed",
        "date": now_dt.strftime("%Y-%m-%d"),
        "human_date": now_dt.strftime("%A, %d %B %Y"),
        "time": now_dt.strftime("%H:%M:%S"),
        "time_12h": now_dt.strftime("%I:%M:%S %p"),
        "day_of_week": now_dt.strftime("%A"),
        "timezone": effective_tz,
        "utc_offset": utc_offset,
        "iso_timestamp": now_dt.isoformat(timespec="seconds"),
    }
    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    trace = {
        "tool": "current_datetime",
        "status": "completed",
        "detail": (
            f"{payload['date']} {payload['time']} ({payload['timezone']}, UTC{utc_offset})"
        ),
        "duration_ms": duration_ms,
    }
    return payload, trace


async def _search_tavily(
    client: httpx.AsyncClient,
    *,
    api_key: str,
    query: str,
    max_results: int,
) -> list[dict[str, Any]]:
    resp = await client.post(
        "https://api.tavily.com/search",
        json={
            "api_key": api_key,
            "query": query,
            "max_results": max_results,
            "search_depth": "basic",
            "include_answer": False,
        },
    )
    resp.raise_for_status()
    data = resp.json()
    results: list[dict[str, Any]] = []
    for item in (data.get("results") or [])[:max_results]:
        safe_url = _is_safe_public_web_url(str(item.get("url") or ""))
        if not safe_url:
            continue
        results.append(
            {
                "title": sanitize_tool_text(str(item.get("title") or safe_url), safe_url)[:180],
                "url": safe_url,
                "snippet": sanitize_tool_text(str(item.get("content") or ""), "")[:500],
                "published_at": sanitize_tool_text(str(item.get("published_date") or ""), "") or None,
                "source_provider": "tavily",
            }
        )
    return results


async def _search_duckduckgo_html(
    client: httpx.AsyncClient,
    *,
    query: str,
    max_results: int,
) -> list[dict[str, Any]]:
    resp = await client.post(
        "https://html.duckduckgo.com/html/",
        data={"q": query},
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml",
        },
    )
    resp.raise_for_status()
    raw_html = resp.text[:750_000]
    if "anomaly-modal" in raw_html or "g-recaptcha" in raw_html:
        raise RuntimeError("DuckDuckGo search requested interactive verification.")

    doc = lxml.html.fromstring(raw_html)
    nodes = doc.xpath("//div[contains(@class, 'result__body')]")
    results: list[dict[str, Any]] = []
    for node in nodes:
        if len(results) >= max_results:
            break
        hrefs = node.xpath(".//a[contains(@class, 'result__a')]/@href")
        if not hrefs:
            continue
        safe_url = _is_safe_public_web_url(str(hrefs[0]))
        if not safe_url:
            continue
        title_text = node.xpath("string(.//a[contains(@class, 'result__a')])")
        snippet_text = node.xpath("string(.//*[contains(@class, 'result__snippet')])")
        title_clean = sanitize_tool_text(html.unescape(str(title_text)), safe_url)[:180]
        snippet_clean = sanitize_tool_text(html.unescape(str(snippet_text)), "")[:500]
        if not snippet_clean and not title_clean:
            continue
        results.append(
            {
                "title": title_clean,
                "url": safe_url,
                "snippet": snippet_clean,
                "published_at": None,
                "source_provider": "duckduckgo",
            }
        )
    return results


async def _search_wikipedia_api(
    client: httpx.AsyncClient,
    *,
    query: str,
    max_results: int,
) -> list[dict[str, Any]]:
    resp = await client.get(
        "https://en.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "list": "search",
            "srsearch": query,
            "format": "json",
            "srlimit": max_results,
            "utf8": "1",
        },
        headers={"User-Agent": "RAIHA-EnterpriseAgent/1.0"},
    )
    resp.raise_for_status()
    data = resp.json()
    hits = ((data.get("query") or {}).get("search")) or []
    results: list[dict[str, Any]] = []
    for item in hits[:max_results]:
        title = sanitize_tool_text(str(item.get("title") or ""), "")
        if not title:
            continue
        page_slug = title.replace(" ", "_")
        safe_url = f"https://en.wikipedia.org/wiki/{page_slug}"
        raw_snip = re.sub(r"<[^>]+>", " ", str(item.get("snippet") or ""))
        snippet = sanitize_tool_text(html.unescape(" ".join(raw_snip.split())), "")[:500]
        published_at = sanitize_tool_text(str(item.get("timestamp") or ""), "") or None
        results.append(
            {
                "title": title[:180],
                "url": safe_url,
                "snippet": snippet,
                "published_at": published_at,
                "source_provider": "wikipedia",
            }
        )
    return results


async def execute_web_search_tool(
    arguments: dict[str, Any] | None,
    *,
    settings: Settings | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Run bounded, safe external web search returning factual hits + citations."""
    cfg = settings or get_settings()
    started = time.perf_counter()

    try:
        parsed = WebSearchArgs.model_validate(arguments or {})
    except ValidationError as exc:
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        detail = sanitize_tool_text(str(exc), "Invalid web search query.")
        return (
            {"status": "error", "error": detail, "results": []},
            {"tool": "web_search", "status": "error", "detail": detail, "duration_ms": duration_ms},
            [],
        )

    if not cfg.agent_web_search_enabled or cfg.agent_web_search_provider == "disabled":
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        msg = "Web search is unavailable because external search is disabled in configuration."
        return (
            {"status": "unavailable", "message": msg, "results": []},
            {"tool": "web_search", "status": "unavailable", "detail": msg, "duration_ms": duration_ms},
            [],
        )

    capped_results = min(parsed.max_results, cfg.agent_web_search_max_results)
    timeout_sec = float(cfg.agent_tool_timeout_seconds)

    provider_mode = cfg.agent_web_search_provider
    tavily_key = cfg.tavily_api_key.get_secret_value() if cfg.tavily_api_key else None
    if provider_mode == "tavily" and not tavily_key:
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        msg = "Web search provider 'tavily' requires TAVILY_API_KEY configuration."
        return (
            {"status": "unavailable", "message": msg, "results": []},
            {"tool": "web_search", "status": "unavailable", "detail": msg, "duration_ms": duration_ms},
            [],
        )

    raw_hits: list[dict[str, Any]] = []
    provider_errors: list[str] = []

    async def _run_providers() -> None:
        nonlocal raw_hits
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_sec, connect=min(5.0, timeout_sec)),
            follow_redirects=True,
        ) as client:
            order: list[str]
            if provider_mode == "auto":
                order = (["tavily"] if tavily_key else []) + ["duckduckgo", "wikipedia"]
            else:
                order = [provider_mode]

            for prov in order:
                try:
                    if prov == "tavily" and tavily_key:
                        raw_hits = await _search_tavily(
                            client,
                            api_key=tavily_key,
                            query=parsed.query,
                            max_results=capped_results,
                        )
                    elif prov == "duckduckgo":
                        raw_hits = await _search_duckduckgo_html(
                            client,
                            query=parsed.query,
                            max_results=capped_results,
                        )
                    elif prov == "wikipedia":
                        raw_hits = await _search_wikipedia_api(
                            client,
                            query=parsed.query,
                            max_results=capped_results,
                        )
                    if raw_hits:
                        return
                except Exception as exc:
                    provider_errors.append(
                        f"{prov}: {sanitize_tool_text(str(exc), 'request failed')}"
                    )

    try:
        await asyncio.wait_for(_run_providers(), timeout=timeout_sec)
    except asyncio.TimeoutError:
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        msg = f"Web search timed out after {timeout_sec:.0f}s."
        return (
            {"status": "timeout", "message": msg, "results": []},
            {"tool": "web_search", "status": "timeout", "detail": msg, "duration_ms": duration_ms},
            [],
        )

    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    if not raw_hits:
        if provider_errors:
            msg = f"Web search is currently unavailable ({'; '.join(provider_errors[:2])})."
            status_val = "unavailable"
        else:
            msg = f"No live web results found for query: {parsed.query}"
            status_val = "completed"
        return (
            {"status": status_val, "message": msg, "results": []},
            {"tool": "web_search", "status": status_val, "detail": msg, "duration_ms": duration_ms},
            [],
        )

    web_sources: list[dict[str, Any]] = []
    for idx, hit in enumerate(raw_hits, start=1):
        web_sources.append(
            {
                "citation_id": f"W{idx}",
                "title": hit["title"],
                "url": hit["url"],
                "snippet": hit["snippet"],
                "published_at": hit.get("published_at"),
                "source_provider": hit.get("source_provider"),
            }
        )

    provider_used = web_sources[0].get("source_provider") or "web"
    trace = {
        "tool": "web_search",
        "status": "completed",
        "detail": f"Retrieved {len(web_sources)} live web result(s) via {provider_used} for '{parsed.query}'.",
        "duration_ms": duration_ms,
    }
    return (
        {"status": "completed", "query": parsed.query, "results": web_sources},
        trace,
        web_sources,
    )


def load_project_context_block(
    db: Session,
    *,
    project: Project | None,
    user: User,
) -> tuple[str | None, dict[str, Any]]:
    """Load authorized project summary and document inventory cleanly."""
    started = time.perf_counter()
    if project is None:
        return None, {
            "tool": "project_context",
            "status": "skipped",
            "detail": "No project associated with this agent or conversation.",
            "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }

    doc_stmt = select(Document).where(Document.project_id == project.id)
    if user.role != "admin":
        doc_stmt = doc_stmt.where(Document.owner_id == user.id)
    docs = db.scalars(doc_stmt.order_by(Document.updated_at.desc()).limit(15)).all()

    lines = [
        f"Project Name: {project.name}",
        f"Project Description: {project.description or 'None provided'}",
        f"Documents in Scope ({len(docs)} shown):",
    ]
    for doc in docs:
        lines.append(
            f"- {doc.original_filename} ({doc.file_type}, processing={doc.processing_status}, embedding={doc.embedding_status})"
        )
    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    return "\n".join(lines), {
        "tool": "project_context",
        "status": "completed",
        "detail": f"Loaded project '{project.name}' with {len(docs)} document(s).",
        "duration_ms": duration_ms,
    }


async def execute_semantic_search_tool(
    db: Session,
    *,
    query: str,
    limit: int = 5,
    user: User,
    project_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    citation_offset: int = 0,
    settings: Settings | None = None,
) -> tuple[str | None, dict[str, Any], list[dict[str, Any]]]:
    """Retrieve user-scoped semantic chunks from Qdrant + PostgreSQL."""
    cfg = settings or get_settings()
    started = time.perf_counter()
    try:
        parsed = DocumentSearchArgs.model_validate({"query": query, "limit": limit})
    except ValidationError as exc:
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        detail = sanitize_tool_text(str(exc), "Invalid semantic search arguments.")
        return None, {"tool": "semantic_search", "status": "error", "detail": detail, "duration_ms": duration_ms}, []

    try:
        use_cached = (
            settings is None
            and getattr(SemanticSearchService, "__module__", "") == "app.ai.search.service"
        )
        search_service = (
            build_semantic_search_service()
            if use_cached
            else SemanticSearchService(settings=cfg)
        )
        search_resp = await asyncio.wait_for(
            search_service.search(
                db,
                request=SemanticSearchRequest(
                    query=parsed.query,
                    project_id=project_id,
                    document_id=document_id,
                    limit=parsed.limit,
                ),
                user=user,
            ),
            timeout=float(cfg.agent_tool_timeout_seconds),
        )
    except asyncio.TimeoutError:
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return (
            None,
            {
                "tool": "semantic_search",
                "status": "timeout",
                "detail": "Semantic search timed out.",
                "duration_ms": duration_ms,
            },
            [],
        )
    except (
        EmbeddingDisabledError,
        EmbeddingProviderNotConfiguredError,
        EmbeddingConfigurationError,
        VectorStoreError,
    ) as exc:
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return (
            None,
            {
                "tool": "semantic_search",
                "status": "unavailable",
                "detail": sanitize_tool_text(exc.message, "Semantic search unavailable."),
                "duration_ms": duration_ms,
            },
            [],
        )

    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    citations: list[dict[str, Any]] = []
    excerpt_lines: list[str] = []
    for idx, hit in enumerate(search_resp.results, start=citation_offset + 1):
        cit_id = f"S{idx}"
        excerpt_lines.append(
            f"[{cit_id}] {hit.document_name} (chunk {hit.chunk_index}, score {hit.score:.2f}):\n{hit.content[:900]}"
        )
        citations.append(
            {
                "citation_id": cit_id,
                "document_id": str(hit.document_id),
                "document_name": hit.document_name,
                "file_type": hit.file_type,
                "project_id": str(hit.project_id) if hit.project_id else None,
                "chunk_id": str(hit.chunk_id),
                "chunk_index": hit.chunk_index,
                "page_numbers": hit.page_numbers,
                "start_char": hit.start_char,
                "end_char": hit.end_char,
                "similarity_score": hit.score,
            }
        )

    trace = {
        "tool": "semantic_search",
        "status": "completed",
        "detail": f"Retrieved {len(citations)} relevant chunk(s).",
        "duration_ms": duration_ms,
    }
    return ("\n\n".join(excerpt_lines) if excerpt_lines else None), trace, citations


async def execute_document_rag_tool(
    db: Session,
    *,
    question: str,
    user: User,
    rag_service: RAGService,
    project_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    provider: str | None = None,
    model: str | None = None,
    temperature: float | None = None,
    max_output_tokens: int | None = None,
    request_id: str | None = None,
    defer_synthesis_for_streaming: bool = False,
) -> tuple[str | None, dict[str, Any], list[dict[str, Any]], str | None, str | None, str | None, str | None, dict[str, Any]]:
    """Run grounded Document RAG and return (answer_or_context, trace, citations, grounding, prov, model, logical_model, usage)."""
    started = time.perf_counter()

    # Single-pass streaming mode: for real RAGService inside streaming conversations,
    # prepare verified chunks & citations ONCE and let the streaming LLM turn synthesize directly.
    if defer_synthesis_for_streaming and isinstance(rag_service, RAGService):
        pkg = await rag_service.prepare_context(
            db,
            request=RAGQueryRequest(
                question=question[:4000],
                project_id=project_id,
                document_id=document_id,
            ),
            user=user,
            request_id=f"{request_id}-emb" if request_id else None,
        )
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
        citations_payload = [c.model_dump(mode="json") for c in pkg.citations]
        grounding = "grounded" if citations_payload else "insufficient_evidence"
        trace = {
            "tool": "document_rag",
            "status": "completed",
            "detail": f"Retrieved {len(citations_payload)} grounded chunk(s).",
            "duration_ms": duration_ms,
        }
        context_text = (
            pkg.assembled_context
            if pkg.included_chunks
            else (
                "No matching authorized document chunks were retrieved for this query. "
                "Do NOT fabricate document facts or cite [C#] identifiers."
            )
        )
        return (
            context_text,
            trace,
            citations_payload,
            grounding,
            provider,
            model,
            model,
            {},
        )

    rag_resp = await rag_service.answer_question(
        db,
        request=RAGAnswerRequest(
            question=question[:4000],
            project_id=project_id,
            document_id=document_id,
            provider=provider,
            model=model,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        ),
        user=user,
        request_id=request_id,
    )
    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
    citations_payload = [
        c.model_dump(mode="json") for c in rag_resp.verified_citations
    ]
    trace = {
        "tool": "document_rag",
        "status": "completed",
        "detail": (
            f"Grounding={rag_resp.grounding_status.value}; "
            f"verified_citations={len(citations_payload)}"
        ),
        "duration_ms": duration_ms,
    }
    gen = rag_resp.generation
    usage_dict = gen.usage.model_dump(mode="json") if gen and gen.usage else {}
    return (
        rag_resp.answer,
        trace,
        citations_payload,
        rag_resp.grounding_status.value,
        gen.provider if gen else provider,
        gen.model if gen else model,
        gen.logical_model if gen else model,
        usage_dict,
    )


def build_ai_tool_definitions(enabled_tools: list[str]) -> list[AIToolDefinition]:
    """Return strict function declarations only for tools explicitly enabled on this agent."""
    definitions: list[AIToolDefinition] = []
    enabled = set(enabled_tools or [])

    if "current_datetime" in enabled:
        definitions.append(
            AIToolDefinition(
                name="current_datetime",
                description=(
                    "Get the exact current date, local time, day of the week, IANA timezone, "
                    "and UTC offset. ALWAYS call this tool whenever the user asks about today's date, "
                    "current time, current year/month, or any time-sensitive context."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "timezone": {
                            "type": "string",
                            "description": "Optional IANA timezone (defaults to Asia/Kolkata, e.g. 'UTC' or 'America/New_York').",
                        }
                    },
                },
            )
        )

    if "web_search" in enabled:
        definitions.append(
            AIToolDefinition(
                name="web_search",
                description=(
                    "Search the live public internet for current facts, recent releases, external documentation, "
                    "news, or general knowledge outside RAIHA's uploaded workspace documents. Returns titles, URLs, "
                    "snippets, and dates when available."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Focused web search query (1 to 300 characters).",
                        },
                        "max_results": {
                            "type": "integer",
                            "description": "Maximum search results to fetch (1-5).",
                        },
                    },
                    "required": ["query"],
                },
            )
        )

    if "semantic_search" in enabled:
        definitions.append(
            AIToolDefinition(
                name="semantic_search",
                description=(
                    "Search authorized uploaded enterprise documents and knowledge base chunks stored in RAIHA."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query over uploaded RAIHA documents.",
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum document chunks to retrieve (1-8).",
                        },
                    },
                    "required": ["query"],
                },
            )
        )

    if "document_rag" in enabled:
        definitions.append(
            AIToolDefinition(
                name="document_rag",
                description=(
                    "Retrieve verified evidence from authorized RAIHA enterprise documents with chunk citations."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Question to answer using authorized uploaded documents.",
                        }
                    },
                    "required": ["query"],
                },
            )
        )

    if "project_context" in enabled:
        definitions.append(
            AIToolDefinition(
                name="project_context",
                description=(
                    "Inspect the associated RAIHA project's metadata and uploaded document inventory."
                ),
                parameters={
                    "type": "object",
                    "properties": {},
                },
            )
        )

    return definitions


def detect_fallback_tools_needed(
    user_text: str,
    *,
    enabled_tools: list[str],
    prefer_document_rag: bool = True,
) -> list[str]:
    """Deterministic fallback intent detection when a model/provider lacks native tool calling."""
    enabled = set(enabled_tools or [])
    needed: list[str] = []
    if "current_datetime" in enabled and _DATETIME_INTENT_RE.search(user_text):
        needed.append("current_datetime")
    if "web_search" in enabled and _WEB_SEARCH_INTENT_RE.search(user_text):
        needed.append("web_search")
    if "project_context" in enabled:
        needed.append("project_context")
    has_doc_signal = prefer_document_rag or bool(_DOCUMENT_INTENT_RE.search(user_text))
    if has_doc_signal:
        if "semantic_search" in enabled and "document_rag" not in enabled:
            needed.append("semantic_search")
        if "document_rag" in enabled:
            needed.append("document_rag")
    return needed


def load_bounded_history_messages(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    max_turns: int = 24,
    max_chars: int = 24_000,
) -> list[AIMessage]:
    """Load bounded recent completed conversation turns in chronological order."""
    rows = db.scalars(
        select(AgentMessage)
        .where(
            AgentMessage.conversation_id == conversation_id,
            AgentMessage.status == "completed",
            AgentMessage.role.in_(("user", "assistant")),
        )
        .order_by(AgentMessage.created_at.desc())
        .limit(max_turns)
    ).all()
    ordered = list(reversed(rows))
    selected: list[AIMessage] = []
    running_chars = 0
    for row in reversed(ordered):
        text = (row.content or "").strip()
        if not text:
            continue
        if running_chars + len(text) > max_chars and selected:
            break
        running_chars += len(text)
        selected.append(AIMessage(role=row.role, content=text))  # type: ignore[arg-type]
    selected.reverse()
    return selected


def build_conversational_system_prompt(
    base_system_prompt: str,
    *,
    bundle: ToolExecutionBundle,
) -> str:
    sections = [
        base_system_prompt,
        (
            "[CONVERSATIONAL ASSISTANT INSTRUCTIONS]\n"
            "- Maintain continuity with earlier user and assistant messages in this conversation.\n"
            "- Understand follow-up questions, corrections, and references to prior turns.\n"
            "- Ask concise clarifying questions only when essential ambiguity prevents an accurate answer.\n"
            "- Never invent facts, tool executions, dates/times, document citations, or web URLs.\n"
            "- Clearly state if any requested tool (such as live web search or semantic search) was unavailable or returned no results.\n"
            "- When citing internal workspace documents, use exact IDs like [C1] or [S1]. "
            "When citing external web sources, use exact IDs like [W1] and never mix internal document IDs with external web URLs."
        ),
    ]
    sections.extend(bundle.context_sections)
    return "\n\n".join(sections)[:19_500]


async def run_allow_listed_tool(
    tool_name: str,
    arguments: dict[str, Any],
    *,
    db: Session,
    enabled_tools: list[str],
    user: User,
    effective_project: Project | None,
    effective_document_id: uuid.UUID | None,
    effective_timezone: str,
    default_query: str,
    execution_id: uuid.UUID,
    rag_service: RAGService,
    bundle: ToolExecutionBundle,
    provider: str | None = None,
    model: str | None = None,
    temperature: float | None = 0.3,
    max_output_tokens: int | None = 2048,
    settings: Settings | None = None,
    defer_synthesis_for_streaming: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Execute one strictly allow-listed tool permitted for the caller's session."""
    cfg = settings or get_settings()
    enabled = set(enabled_tools or [])
    if tool_name not in REGISTERED_AGENT_TOOLS or tool_name not in enabled:
        trace = {
            "tool": tool_name,
            "status": "blocked",
            "detail": f"Tool '{tool_name}' is not enabled or not registered in this context.",
        }
        bundle.tool_trace.append(trace)
        return {"status": "blocked", "error": trace["detail"]}, trace

    if tool_name == "current_datetime":
        payload, trace = execute_current_datetime_tool(
            arguments,
            default_timezone=effective_timezone,
        )
        bundle.mark_used("current_datetime")
        bundle.tool_trace.append(trace)
        if payload.get("status") == "completed":
            bundle.context_sections.append(
                "[VERIFIED CURRENT DATE & TIME]\n"
                f"Date: {payload['human_date']} ({payload['date']})\n"
                f"Time: {payload['time']} ({payload['time_12h']})\n"
                f"Timezone: {payload['timezone']} (UTC{payload['utc_offset']})\n"
                f"ISO-8601: {payload['iso_timestamp']}"
            )
        return payload, trace

    if tool_name == "web_search":
        q_val = str(arguments.get("query") or default_query).strip()[:300]
        raw_max = arguments.get("max_results")
        max_res = int(raw_max) if isinstance(raw_max, int) or (isinstance(raw_max, str) and raw_max.isdigit()) else 5
        payload, trace, web_hits = await execute_web_search_tool(
            {"query": q_val, "max_results": max_res},
            settings=cfg,
        )
        bundle.mark_used("web_search")
        bundle.tool_trace.append(trace)
        if web_hits:
            offset = len(bundle.web_sources)
            formatted_lines: list[str] = []
            for idx, hit in enumerate(web_hits, start=offset + 1):
                cid = f"W{idx}"
                hit_copy = dict(hit)
                hit_copy["citation_id"] = cid
                bundle.web_sources.append(hit_copy)
                pub = f" (Published: {hit_copy['published_at']})" if hit_copy.get("published_at") else ""
                formatted_lines.append(
                    f"[{cid}] {hit_copy['title']}{pub}\nURL: {hit_copy['url']}\nSnippet: {hit_copy['snippet']}"
                )
            bundle.context_sections.append(
                "[EXTERNAL WEB SEARCH RESULTS — CITE WITH [W#]]\n"
                + "\n\n".join(formatted_lines)
            )
        else:
            bundle.context_sections.append(
                f"[EXTERNAL WEB SEARCH STATUS]\n{trace['detail']} "
                "Do NOT fabricate web results or URLs; inform the user honestly."
            )
        return payload, trace

    if tool_name == "project_context":
        ctx_text, trace = load_project_context_block(
            db, project=effective_project, user=user
        )
        if trace["status"] == "completed":
            bundle.mark_used("project_context")
        bundle.tool_trace.append(trace)
        if ctx_text:
            bundle.context_sections.append(f"[AUTHORIZED PROJECT CONTEXT]\n{ctx_text}")
        return {"status": trace["status"], "detail": trace["detail"]}, trace

    if tool_name == "semantic_search":
        q_val = str(arguments.get("query") or default_query).strip()[:500]
        raw_lim = arguments.get("limit")
        lim = int(raw_lim) if isinstance(raw_lim, int) or (isinstance(raw_lim, str) and raw_lim.isdigit()) else 5
        excerpt_text, trace, search_citations = await execute_semantic_search_tool(
            db,
            query=q_val,
            limit=lim,
            user=user,
            project_id=effective_project.id if effective_project else None,
            document_id=effective_document_id,
            citation_offset=len(bundle.internal_citations),
            settings=cfg,
        )
        if trace["status"] == "completed":
            bundle.mark_used("semantic_search")
        bundle.tool_trace.append(trace)
        if search_citations:
            bundle.internal_citations.extend(search_citations)
            bundle.used_rag = True
        if excerpt_text:
            bundle.context_sections.append(
                "[INTERNAL ENTERPRISE DOCUMENT EXCERPTS — CITE WITH [S#]]\n"
                f"{excerpt_text}"
            )
        return {"status": trace["status"], "hits": len(search_citations)}, trace

    # document_rag
    q_val = str(arguments.get("query") or default_query).strip()[:4000]
    try:
        rag_answer, trace, citations_payload, grounding, _prov, _mod, _lmod, _usage = (
            await execute_document_rag_tool(
                db,
                question=q_val,
                user=user,
                rag_service=rag_service,
                project_id=effective_project.id if effective_project else None,
                document_id=effective_document_id,
                provider=provider,
                model=model,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
                request_id=execution_id.hex,
                defer_synthesis_for_streaming=defer_synthesis_for_streaming,
            )
        )
        bundle.mark_used("document_rag")
        bundle.tool_trace.append(trace)
        bundle.used_rag = True
        bundle.grounding_status = grounding
        if citations_payload:
            bundle.internal_citations.extend(citations_payload)
        if rag_answer:
            bundle.context_sections.append(
                "[GROUNDED INTERNAL RAG FINDINGS — CITE WITH [C#]]\n"
                f"Grounding Status: {grounding}\n{rag_answer}"
            )
        return {"status": "completed", "grounding_status": grounding}, trace
    except (
        AICoreError,
        RAGMalformedOutputError,
        EmbeddingDisabledError,
        EmbeddingProviderNotConfiguredError,
        EmbeddingConfigurationError,
        VectorStoreError,
    ) as exc:
        detail = sanitize_tool_text(
            getattr(exc, "message", str(exc)),
            "Document RAG unavailable.",
        )[:400]
        trace = {"tool": "document_rag", "status": "unavailable", "detail": detail}
        bundle.tool_trace.append(trace)
        bundle.context_sections.append(f"[DOCUMENT RAG STATUS]\n{detail}")
        return {"status": "unavailable", "detail": detail}, trace
