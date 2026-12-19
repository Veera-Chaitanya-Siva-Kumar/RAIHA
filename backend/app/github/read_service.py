"""Snapshot-pinned Stage 2D read service for GitHub repository inventory, tree, and file metadata."""

from __future__ import annotations

import codecs
import hashlib
import math
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from threading import Lock
from typing import Any, Literal

from sqlalchemy import (
    BigInteger,
    Boolean,
    Integer,
    String,
    and_,
    cast,
    func,
    literal,
    select,
    true,
    union_all,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Session

from app.github.eligibility import validate_raw_git_path
from app.github.exceptions import (
    GitHubContentRateLimitError,
    GitHubContentUnavailableError,
    GitHubFileContentUnavailableError,
    GitHubInvalidPathError,
    GitHubResourceNotFoundError,
    GitHubSnapshotChangedError,
    GitHubUnsupportedEncodingError,
)
from app.github.schemas import (
    GitHubFileClassificationSummary,
    GitHubRedactionFindingPublicItem,
    GitHubRepositoryFileContentResponse,
    GitHubRepositoryFileDetailResponse,
    GitHubRepositoryFileItemResponse,
    GitHubRepositoryFileListResponse,
    GitHubRepositoryTreeResponse,
    GitHubTreeDirectoryItem,
    GitHubTreeFileItem,
)
from app.models.github import (
    GitHubRepository,
    GitHubRepositoryClassificationRun,
    GitHubRepositoryFile,
    GitHubRepositoryFileClassification,
    GitHubRepositorySync,
)
from app.services.storage_service import LocalStorageBackend, StorageError

MAX_REDACTION_FINDINGS_RETURNED = 100
MAX_SEARCH_LENGTH = 256
EMPTY_BYTES_SHA256 = hashlib.sha256(b"").hexdigest()

SortByOption = Literal[
    "path",
    "size_bytes",
    "sanitized_size_bytes",
    "language",
    "category",
]
SortOrderOption = Literal["asc", "desc"]


@dataclass(frozen=True, slots=True)
class PinnedFileContext:
    """Internal snapshot-pinned file record; NEVER expose directly in API responses."""

    repository_id: uuid.UUID
    owner_id: uuid.UUID
    sync_id: uuid.UUID
    commit_sha: str
    branch: str | None
    classification_run_id: uuid.UUID | None
    classifier_version: str | None
    file_id: uuid.UUID
    path: str
    git_mode: str
    blob_sha: str | None
    size_bytes: int
    sanitized_size_bytes: int | None
    sanitized_storage_key: str | None
    sanitized_sha256: str | None
    is_binary: bool
    is_symlink: bool
    is_submodule: bool
    encoding: str | None
    retrieval_status: str
    redaction_status: str
    skip_reason: str | None
    error_code: str | None
    redactions_count: int
    redaction_findings: list[dict[str, Any]]
    processed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    classification: GitHubFileClassificationSummary | None


def escape_like_pattern(value: str) -> str:
    """Escape SQL LIKE wildcard characters using backslash as the escape char."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def validate_dir_path(raw_dir_path: str | None) -> str:
    """Validate optional repository directory filter against Git path safety rules."""
    if raw_dir_path is None or raw_dir_path == "":
        return ""
    if raw_dir_path.strip() == "":
        raise GitHubInvalidPathError(
            "Directory path cannot be whitespace-only (GITHUB_INVALID_PATH)."
        )
    validated = validate_raw_git_path(raw_dir_path)
    if validated is None:
        raise GitHubInvalidPathError(
            "Directory path failed Git path validation (GITHUB_INVALID_PATH)."
        )
    return validated


def _validate_printable_token(
    raw_value: str | None,
    *,
    field_name: str,
    max_length: int,
) -> str | None:
    if raw_value is None:
        return None
    if "\x00" in raw_value or any(
        ord(ch) < 32 or ord(ch) == 127 for ch in raw_value
    ):
        raise GitHubInvalidPathError(
            f"{field_name} contains unsupported control characters (GITHUB_INVALID_PATH)."
        )
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    if len(cleaned) > max_length:
        raise GitHubInvalidPathError(
            f"{field_name} exceeds maximum length of {max_length} characters (GITHUB_INVALID_PATH)."
        )
    return cleaned


def _build_repo_ctx_cte(repo_id: uuid.UUID, owner_id: uuid.UUID):
    """Single-CTE anchor binding repository, active sync, and active classification run."""
    r = GitHubRepository.__table__
    s = GitHubRepositorySync.__table__
    cr = GitHubRepositoryClassificationRun.__table__

    return (
        select(
            r.c.id.label("repo_id"),
            r.c.owner_id.label("owner_id"),
            r.c.active_sync_id.label("active_sync_id"),
            s.c.id.label("sync_id"),
            s.c.commit_sha.label("commit_sha"),
            s.c.branch.label("branch"),
            s.c.sync_scope.label("sync_scope"),
            s.c.files_indexed.label("files_indexed"),
            cr.c.id.label("classification_run_id"),
            cr.c.classifier_version.label("classifier_version"),
        )
        .select_from(
            r.outerjoin(
                s,
                and_(
                    s.c.id == r.c.active_sync_id,
                    s.c.repository_id == r.c.id,
                    s.c.owner_id == r.c.owner_id,
                ),
            ).outerjoin(
                cr,
                and_(
                    cr.c.sync_id == s.c.id,
                    cr.c.repository_id == r.c.id,
                    cr.c.owner_id == r.c.owner_id,
                    cr.c.is_active.is_(True),
                ),
            )
        )
        .where(r.c.id == repo_id, r.c.owner_id == owner_id)
        .cte("repo_ctx")
    )


def _classification_from_row(row: Any) -> GitHubFileClassificationSummary | None:
    if row.fc_status is None:
        return None
    return GitHubFileClassificationSummary(
        classification_status=str(row.fc_status),
        language=row.fc_language,
        category=str(row.fc_category),
        is_test=bool(row.fc_is_test),
        is_config=bool(row.fc_is_config),
        is_infrastructure=bool(row.fc_is_infrastructure),
        is_documentation=bool(row.fc_is_documentation),
        is_build=bool(row.fc_is_build),
        is_manifest=bool(row.fc_is_manifest),
        is_generated=bool(row.fc_is_generated),
        detection_method=str(row.fc_detection_method),
        confidence=str(row.fc_confidence),
    )


def sanitize_redaction_findings(
    raw_findings: Any,
    *,
    persisted_count: int,
    max_items: int = MAX_REDACTION_FINDINGS_RETURNED,
) -> tuple[list[GitHubRedactionFindingPublicItem], bool]:
    """Allowlist ONLY {category, line, confidence}, sort deterministically, and cap output."""
    normalized: list[GitHubRedactionFindingPublicItem] = []
    if isinstance(raw_findings, list):
        for entry in raw_findings:
            if not isinstance(entry, dict):
                continue
            raw_category = entry.get("category")
            category = str(raw_category or "unknown").strip()[:64] or "unknown"
            raw_line = entry.get("line")
            try:
                line = int(raw_line) if raw_line is not None else 1
            except (TypeError, ValueError):
                line = 1
            if line < 1:
                line = 1
            raw_conf = entry.get("confidence")
            confidence = str(raw_conf or "medium").strip()[:32] or "medium"
            normalized.append(
                GitHubRedactionFindingPublicItem(
                    category=category,
                    line=line,
                    confidence=confidence,
                )
            )

    normalized.sort(key=lambda item: (item.line, item.category, item.confidence))
    capped = normalized[:max_items]
    truncated = len(normalized) > max_items or persisted_count > len(capped)
    return capped, truncated


def decode_sanitized_utf8_strict(
    raw_bytes: bytes, *, truncated: bool
) -> tuple[str, int]:
    """Decode bounded UTF-8 strictly; trim only an incomplete valid trailing codepoint when truncated."""
    if not truncated:
        try:
            text = raw_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise GitHubUnsupportedEncodingError() from exc
        return text, len(raw_bytes)

    decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
    try:
        text = decoder.decode(raw_bytes, final=False)
    except UnicodeDecodeError as exc:
        raise GitHubUnsupportedEncodingError() from exc

    rem, _ = decoder.getstate()
    # IncrementalDecoder buffers 2-byte UTF-16 surrogate prefixes (\xED\xA0..\xBF) awaiting byte 3; reject immediately.
    if len(rem) >= 2 and rem[0] == 0xED and rem[1] >= 0xA0:
        raise GitHubUnsupportedEncodingError()

    returned_bytes = len(raw_bytes) - len(rem)
    return text, returned_bytes


class InMemoryGitHubContentRateLimiter:
    """Process-local sliding-window per-user rate limiter for sanitized file content reads.

    Note: This limiter enforces limits within a single backend worker process and will
    need a shared backing store (e.g., Redis or PostgreSQL) if horizontally scaled.
    """

    def __init__(
        self,
        max_requests: int = 60,
        window_seconds: int = 60,
        *,
        clock: Callable[[], float] = time.monotonic,
        max_tracked_users: int = 1024,
    ) -> None:
        if max_requests < 1:
            raise ValueError("max_requests must be >= 1")
        if window_seconds < 1:
            raise ValueError("window_seconds must be >= 1")
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clock = clock
        self._max_tracked_users = max_tracked_users
        self._buckets: dict[str, deque[float]] = {}
        self._lock = Lock()

    def _evict_stale_buckets_unlocked(self, cutoff: float) -> None:
        stale_keys = [
            key
            for key, bucket in self._buckets.items()
            if not bucket or bucket[-1] <= cutoff
        ]
        for key in stale_keys:
            del self._buckets[key]

    def check(self, user_id: uuid.UUID) -> None:
        now = self._clock()
        cutoff = now - float(self.window_seconds)
        user_key = str(user_id)

        with self._lock:
            bucket = self._buckets.get(user_key)
            if bucket is not None:
                while bucket and bucket[0] <= cutoff:
                    bucket.popleft()
                if not bucket:
                    del self._buckets[user_key]
                    bucket = None

            if len(self._buckets) >= self._max_tracked_users:
                self._evict_stale_buckets_unlocked(cutoff)

            if bucket is not None and len(bucket) >= self.max_requests:
                retry_after = max(1, math.ceil((bucket[0] + self.window_seconds) - now))
                raise GitHubContentRateLimitError(retry_after_seconds=retry_after)

            if bucket is None:
                bucket = deque()
                self._buckets[user_key] = bucket
            bucket.append(now)


def compute_has_sanitized_content(ctx: PinnedFileContext) -> bool:
    """Verify Stage 2B persisted invariants before advertising readable sanitized content."""
    if ctx.retrieval_status != "retrieved":
        return False
    if ctx.redaction_status not in ("clean", "redacted"):
        return False
    if ctx.is_binary or ctx.is_symlink or ctx.is_submodule:
        return False
    if ctx.sanitized_size_bytes == 0:
        return (
            ctx.sanitized_storage_key is None
            and ctx.sanitized_sha256 == EMPTY_BYTES_SHA256
        )
    return (
        (ctx.sanitized_size_bytes or 0) > 0
        and bool(ctx.sanitized_storage_key)
        and bool(ctx.sanitized_sha256)
    )


class GitHubRepositoryReadService:
    """Snapshot-pinned read operations over active GitHub repository snapshots."""

    @staticmethod
    def list_files(
        db: Session,
        *,
        owner_id: uuid.UUID,
        repo_id: uuid.UUID,
        sync_id: uuid.UUID | None = None,
        dir_path: str | None = None,
        search: str | None = None,
        language: str | None = None,
        category: str | None = None,
        is_generated: bool | None = None,
        is_test: bool | None = None,
        retrieval_status: str | None = None,
        sort_by: SortByOption = "path",
        sort_order: SortOrderOption = "asc",
        limit: int = 50,
        offset: int = 0,
    ) -> GitHubRepositoryFileListResponse:
        validated_dir = validate_dir_path(dir_path)
        validated_search = _validate_printable_token(
            search, field_name="search", max_length=MAX_SEARCH_LENGTH
        )
        validated_language = _validate_printable_token(
            language, field_name="language", max_length=64
        )
        validated_category = _validate_printable_token(
            category, field_name="category", max_length=32
        )
        validated_retrieval_status = _validate_printable_token(
            retrieval_status, field_name="retrieval_status", max_length=32
        )

        f = GitHubRepositoryFile.__table__
        fc = GitHubRepositoryFileClassification.__table__
        repo_ctx_cte = _build_repo_ctx_cte(repo_id, owner_id)

        filter_clauses: list[Any] = [
            repo_ctx_cte.c.sync_id.is_not(None),
            repo_ctx_cte.c.sync_scope != "tree_discovery",
        ]
        if sync_id is not None:
            filter_clauses.append(repo_ctx_cte.c.active_sync_id == sync_id)
        if validated_dir:
            dir_prefix = f"{escape_like_pattern(validated_dir)}/%"
            filter_clauses.append(f.c.path.like(dir_prefix, escape="\\"))
        if validated_search is not None:
            search_pattern = f"%{escape_like_pattern(validated_search)}%"
            filter_clauses.append(f.c.path.ilike(search_pattern, escape="\\"))
        if validated_language is not None:
            filter_clauses.append(fc.c.primary_language == validated_language)
        if validated_category is not None:
            filter_clauses.append(fc.c.file_category == validated_category)
        if is_generated is not None:
            filter_clauses.append(fc.c.is_generated.is_(is_generated))
        if is_test is not None:
            filter_clauses.append(fc.c.is_test.is_(is_test))
        if validated_retrieval_status is not None:
            filter_clauses.append(f.c.retrieval_status == validated_retrieval_status)

        matched_cte = (
            select(
                f.c.id.label("file_id"),
                f.c.path.label("path"),
                f.c.git_mode.label("git_mode"),
                f.c.blob_sha.label("blob_sha"),
                f.c.size_bytes.label("size_bytes"),
                f.c.sanitized_size_bytes.label("sanitized_size_bytes"),
                f.c.is_binary.label("is_binary"),
                f.c.is_symlink.label("is_symlink"),
                f.c.is_submodule.label("is_submodule"),
                f.c.encoding.label("encoding"),
                f.c.retrieval_status.label("retrieval_status"),
                f.c.redaction_status.label("redaction_status"),
                f.c.skip_reason.label("skip_reason"),
                f.c.error_code.label("error_code"),
                f.c.redactions_count.label("redactions_count"),
                fc.c.classification_status.label("fc_status"),
                fc.c.primary_language.label("fc_language"),
                fc.c.file_category.label("fc_category"),
                fc.c.is_test.label("fc_is_test"),
                fc.c.is_config.label("fc_is_config"),
                fc.c.is_infrastructure.label("fc_is_infrastructure"),
                fc.c.is_documentation.label("fc_is_documentation"),
                fc.c.is_build.label("fc_is_build"),
                fc.c.is_manifest.label("fc_is_manifest"),
                fc.c.is_generated.label("fc_is_generated"),
                fc.c.detection_method.label("fc_detection_method"),
                fc.c.confidence.label("fc_confidence"),
            )
            .select_from(
                repo_ctx_cte.join(
                    f,
                    and_(
                        f.c.sync_id == repo_ctx_cte.c.sync_id,
                        f.c.repository_id == repo_ctx_cte.c.repo_id,
                        f.c.owner_id == repo_ctx_cte.c.owner_id,
                    ),
                ).outerjoin(
                    fc,
                    and_(
                        fc.c.file_id == f.c.id,
                        fc.c.classification_run_id == repo_ctx_cte.c.classification_run_id,
                        fc.c.sync_id == repo_ctx_cte.c.sync_id,
                        fc.c.repository_id == repo_ctx_cte.c.repo_id,
                        fc.c.owner_id == repo_ctx_cte.c.owner_id,
                    ),
                )
            )
            .where(*filter_clauses)
            .cte("matched_files")
        )

        sort_column_map = {
            "path": matched_cte.c.path,
            "size_bytes": matched_cte.c.size_bytes,
            "sanitized_size_bytes": matched_cte.c.sanitized_size_bytes,
            "language": matched_cte.c.fc_language,
            "category": matched_cte.c.fc_category,
        }
        primary_col = sort_column_map[sort_by]
        if sort_order == "desc":
            primary_expr = primary_col.desc().nulls_last()
        else:
            primary_expr = primary_col.asc().nulls_last()

        order_clauses: list[Any] = [primary_expr]
        if sort_by != "path":
            order_clauses.append(matched_cte.c.path.asc())
        order_clauses.append(matched_cte.c.file_id.asc())

        count_subq = select(func.count()).select_from(matched_cte).scalar_subquery()
        paged_subq = (
            select(matched_cte)
            .order_by(*order_clauses)
            .limit(limit)
            .offset(offset)
            .subquery("paged")
        )

        stmt = (
            select(
                repo_ctx_cte,
                count_subq.label("total_count"),
                paged_subq,
            )
            .select_from(repo_ctx_cte.outerjoin(paged_subq, true()))
            .order_by(
                *(
                    [
                        (
                            paged_subq.c[sort_column_map[sort_by].key]
                            .desc()
                            .nulls_last()
                            if sort_order == "desc"
                            else paged_subq.c[sort_column_map[sort_by].key]
                            .asc()
                            .nulls_last()
                        )
                    ]
                    + (
                        [paged_subq.c.path.asc().nulls_last()]
                        if sort_by != "path"
                        else []
                    )
                    + [paged_subq.c.file_id.asc().nulls_last()]
                )
            )
        )

        rows = db.execute(stmt).all()
        if not rows:
            raise GitHubResourceNotFoundError("Registered repository was not found.")

        anchor = rows[0]
        if sync_id is not None and anchor.active_sync_id != sync_id:
            raise GitHubSnapshotChangedError(active_sync_id=anchor.active_sync_id)

        has_source_snapshot = (
            anchor.sync_id is not None and anchor.sync_scope != "tree_discovery"
        )
        if not has_source_snapshot:
            return GitHubRepositoryFileListResponse(
                repository_id=anchor.repo_id,
                has_source_snapshot=False,
                sync_id=anchor.sync_id,
                commit_sha=anchor.commit_sha,
                branch=anchor.branch,
                sync_scope=anchor.sync_scope,
                classification_run_id=None,
                classifier_version=None,
                total=0,
                limit=limit,
                offset=offset,
                items=[],
            )

        items = [
            GitHubRepositoryFileItemResponse(
                id=row.file_id,
                path=row.path,
                git_mode=row.git_mode,
                blob_sha=row.blob_sha,
                size_bytes=int(row.size_bytes),
                sanitized_size_bytes=(
                    int(row.sanitized_size_bytes)
                    if row.sanitized_size_bytes is not None
                    else None
                ),
                is_binary=bool(row.is_binary),
                is_symlink=bool(row.is_symlink),
                is_submodule=bool(row.is_submodule),
                encoding=row.encoding,
                retrieval_status=row.retrieval_status,
                redaction_status=row.redaction_status,
                skip_reason=row.skip_reason,
                error_code=row.error_code,
                redactions_count=int(row.redactions_count or 0),
                classification=_classification_from_row(row),
            )
            for row in rows
            if row.file_id is not None
        ]

        return GitHubRepositoryFileListResponse(
            repository_id=anchor.repo_id,
            has_source_snapshot=True,
            sync_id=anchor.sync_id,
            commit_sha=anchor.commit_sha,
            branch=anchor.branch,
            sync_scope=anchor.sync_scope,
            classification_run_id=anchor.classification_run_id,
            classifier_version=anchor.classifier_version,
            total=int(anchor.total_count or 0),
            limit=limit,
            offset=offset,
            items=items,
        )

    @staticmethod
    def get_tree(
        db: Session,
        *,
        owner_id: uuid.UUID,
        repo_id: uuid.UUID,
        sync_id: uuid.UUID | None = None,
        dir_path: str | None = None,
    ) -> GitHubRepositoryTreeResponse:
        validated_dir = validate_dir_path(dir_path)

        f = GitHubRepositoryFile.__table__
        fc = GitHubRepositoryFileClassification.__table__
        repo_ctx_cte = _build_repo_ctx_cte(repo_id, owner_id)

        scope_filters: list[Any] = [
            repo_ctx_cte.c.sync_id.is_not(None),
            repo_ctx_cte.c.sync_scope != "tree_discovery",
        ]
        if sync_id is not None:
            scope_filters.append(repo_ctx_cte.c.active_sync_id == sync_id)
        if validated_dir:
            dir_prefix = f"{escape_like_pattern(validated_dir)}/%"
            scope_filters.append(f.c.path.like(dir_prefix, escape="\\"))
            rel_path_expr = func.substr(f.c.path, len(validated_dir) + 2)
        else:
            rel_path_expr = f.c.path

        scoped_cte = (
            select(
                f.c.id.label("file_id"),
                f.c.path.label("path"),
                rel_path_expr.label("rel_path"),
                f.c.git_mode.label("git_mode"),
                f.c.blob_sha.label("blob_sha"),
                f.c.size_bytes.label("size_bytes"),
                f.c.sanitized_size_bytes.label("sanitized_size_bytes"),
                f.c.is_binary.label("is_binary"),
                f.c.is_symlink.label("is_symlink"),
                f.c.is_submodule.label("is_submodule"),
                f.c.retrieval_status.label("retrieval_status"),
                f.c.redaction_status.label("redaction_status"),
                f.c.skip_reason.label("skip_reason"),
                f.c.error_code.label("error_code"),
                f.c.redactions_count.label("redactions_count"),
                repo_ctx_cte.c.classification_run_id.label("classification_run_id"),
                repo_ctx_cte.c.sync_id.label("sync_id"),
                repo_ctx_cte.c.repo_id.label("repo_id"),
                repo_ctx_cte.c.owner_id.label("owner_id"),
            )
            .select_from(
                repo_ctx_cte.join(
                    f,
                    and_(
                        f.c.sync_id == repo_ctx_cte.c.sync_id,
                        f.c.repository_id == repo_ctx_cte.c.repo_id,
                        f.c.owner_id == repo_ctx_cte.c.owner_id,
                    ),
                )
            )
            .where(*scope_filters)
            .cte("scoped_tree_files")
        )

        dir_name_expr = func.split_part(scoped_cte.c.rel_path, "/", 1)
        dir_select = (
            select(
                literal("dir").label("entry_kind"),
                dir_name_expr.label("entry_name"),
                cast(None, PG_UUID(as_uuid=True)).label("file_id"),
                cast(None, String(1024)).label("file_path"),
                cast(None, String(16)).label("git_mode"),
                cast(None, String(64)).label("blob_sha"),
                func.coalesce(func.sum(scoped_cte.c.size_bytes), 0).label(
                    "size_bytes"
                ),
                cast(None, BigInteger).label("sanitized_size_bytes"),
                cast(None, Boolean).label("is_binary"),
                cast(None, Boolean).label("is_symlink"),
                cast(None, Boolean).label("is_submodule"),
                cast(None, String(32)).label("retrieval_status"),
                cast(None, String(32)).label("redaction_status"),
                cast(None, String(64)).label("skip_reason"),
                cast(None, String(64)).label("error_code"),
                cast(0, Integer).label("redactions_count"),
                func.count().label("dir_files_count"),
                func.count()
                .filter(scoped_cte.c.retrieval_status == "retrieved")
                .label("dir_retrieved_count"),
                func.count()
                .filter(scoped_cte.c.redaction_status == "redacted")
                .label("dir_redacted_count"),
                cast(None, String(32)).label("fc_status"),
                cast(None, String(64)).label("fc_language"),
                cast(None, String(32)).label("fc_category"),
                cast(None, Boolean).label("fc_is_test"),
                cast(None, Boolean).label("fc_is_config"),
                cast(None, Boolean).label("fc_is_infrastructure"),
                cast(None, Boolean).label("fc_is_documentation"),
                cast(None, Boolean).label("fc_is_build"),
                cast(None, Boolean).label("fc_is_manifest"),
                cast(None, Boolean).label("fc_is_generated"),
                cast(None, String(32)).label("fc_detection_method"),
                cast(None, String(16)).label("fc_confidence"),
            )
            .where(func.strpos(scoped_cte.c.rel_path, "/") > 0)
            .group_by(dir_name_expr)
        )

        file_select = (
            select(
                literal("file").label("entry_kind"),
                scoped_cte.c.rel_path.label("entry_name"),
                scoped_cte.c.file_id.label("file_id"),
                scoped_cte.c.path.label("file_path"),
                scoped_cte.c.git_mode.label("git_mode"),
                scoped_cte.c.blob_sha.label("blob_sha"),
                cast(scoped_cte.c.size_bytes, BigInteger).label("size_bytes"),
                scoped_cte.c.sanitized_size_bytes.label("sanitized_size_bytes"),
                scoped_cte.c.is_binary.label("is_binary"),
                scoped_cte.c.is_symlink.label("is_symlink"),
                scoped_cte.c.is_submodule.label("is_submodule"),
                scoped_cte.c.retrieval_status.label("retrieval_status"),
                scoped_cte.c.redaction_status.label("redaction_status"),
                scoped_cte.c.skip_reason.label("skip_reason"),
                scoped_cte.c.error_code.label("error_code"),
                scoped_cte.c.redactions_count.label("redactions_count"),
                cast(0, BigInteger).label("dir_files_count"),
                cast(0, BigInteger).label("dir_retrieved_count"),
                cast(0, BigInteger).label("dir_redacted_count"),
                fc.c.classification_status.label("fc_status"),
                fc.c.primary_language.label("fc_language"),
                fc.c.file_category.label("fc_category"),
                fc.c.is_test.label("fc_is_test"),
                fc.c.is_config.label("fc_is_config"),
                fc.c.is_infrastructure.label("fc_is_infrastructure"),
                fc.c.is_documentation.label("fc_is_documentation"),
                fc.c.is_build.label("fc_is_build"),
                fc.c.is_manifest.label("fc_is_manifest"),
                fc.c.is_generated.label("fc_is_generated"),
                fc.c.detection_method.label("fc_detection_method"),
                fc.c.confidence.label("fc_confidence"),
            )
            .select_from(
                scoped_cte.outerjoin(
                    fc,
                    and_(
                        fc.c.file_id == scoped_cte.c.file_id,
                        fc.c.classification_run_id == scoped_cte.c.classification_run_id,
                        fc.c.sync_id == scoped_cte.c.sync_id,
                        fc.c.repository_id == scoped_cte.c.repo_id,
                        fc.c.owner_id == scoped_cte.c.owner_id,
                    ),
                )
            )
            .where(func.strpos(scoped_cte.c.rel_path, "/") == 0)
        )

        entries_subq = union_all(dir_select, file_select).subquery("tree_entries")
        stmt = (
            select(repo_ctx_cte, entries_subq)
            .select_from(repo_ctx_cte.outerjoin(entries_subq, true()))
            .order_by(
                entries_subq.c.entry_kind.asc().nulls_last(),
                entries_subq.c.entry_name.asc().nulls_last(),
                entries_subq.c.file_id.asc().nulls_last(),
            )
        )

        rows = db.execute(stmt).all()
        if not rows:
            raise GitHubResourceNotFoundError("Registered repository was not found.")

        anchor = rows[0]
        if sync_id is not None and anchor.active_sync_id != sync_id:
            raise GitHubSnapshotChangedError(active_sync_id=anchor.active_sync_id)

        has_source_snapshot = (
            anchor.sync_id is not None and anchor.sync_scope != "tree_discovery"
        )
        if not has_source_snapshot:
            return GitHubRepositoryTreeResponse(
                repository_id=anchor.repo_id,
                has_source_snapshot=False,
                sync_id=anchor.sync_id,
                commit_sha=anchor.commit_sha,
                branch=anchor.branch,
                sync_scope=anchor.sync_scope,
                classification_run_id=None,
                classifier_version=None,
                dir_path=validated_dir,
                total_entries=0,
                directories=[],
                files=[],
            )

        directories: list[GitHubTreeDirectoryItem] = []
        files: list[GitHubTreeFileItem] = []
        for row in rows:
            if row.entry_kind is None:
                continue
            if row.entry_kind == "dir":
                dir_item_path = (
                    f"{validated_dir}/{row.entry_name}"
                    if validated_dir
                    else row.entry_name
                )
                directories.append(
                    GitHubTreeDirectoryItem(
                        name=row.entry_name,
                        path=dir_item_path,
                        files_count=int(row.dir_files_count or 0),
                        total_size_bytes=int(row.size_bytes or 0),
                        retrieved_files_count=int(row.dir_retrieved_count or 0),
                        redacted_files_count=int(row.dir_redacted_count or 0),
                    )
                )
            elif row.entry_kind == "file" and row.file_id is not None:
                files.append(
                    GitHubTreeFileItem(
                        id=row.file_id,
                        name=row.entry_name,
                        path=row.file_path,
                        git_mode=row.git_mode,
                        blob_sha=row.blob_sha,
                        size_bytes=int(row.size_bytes),
                        sanitized_size_bytes=(
                            int(row.sanitized_size_bytes)
                            if row.sanitized_size_bytes is not None
                            else None
                        ),
                        is_binary=bool(row.is_binary),
                        is_symlink=bool(row.is_symlink),
                        is_submodule=bool(row.is_submodule),
                        retrieval_status=row.retrieval_status,
                        redaction_status=row.redaction_status,
                        skip_reason=row.skip_reason,
                        error_code=row.error_code,
                        redactions_count=int(row.redactions_count or 0),
                        classification=_classification_from_row(row),
                    )
                )

        return GitHubRepositoryTreeResponse(
            repository_id=anchor.repo_id,
            has_source_snapshot=True,
            sync_id=anchor.sync_id,
            commit_sha=anchor.commit_sha,
            branch=anchor.branch,
            sync_scope=anchor.sync_scope,
            classification_run_id=anchor.classification_run_id,
            classifier_version=anchor.classifier_version,
            dir_path=validated_dir,
            total_entries=len(directories) + len(files),
            directories=directories,
            files=files,
        )

    @staticmethod
    def get_snapshot_pinned_file_context(
        db: Session,
        *,
        owner_id: uuid.UUID,
        repo_id: uuid.UUID,
        file_id: uuid.UUID,
        sync_id: uuid.UUID | None = None,
    ) -> PinnedFileContext:
        """Fetch a single file and its active classification under one snapshot CTE (reusable by Stage 2D-2)."""
        f = GitHubRepositoryFile.__table__
        fc = GitHubRepositoryFileClassification.__table__
        repo_ctx_cte = _build_repo_ctx_cte(repo_id, owner_id)

        file_join_conditions: list[Any] = [
            f.c.id == file_id,
            f.c.sync_id == repo_ctx_cte.c.sync_id,
            f.c.repository_id == repo_ctx_cte.c.repo_id,
            f.c.owner_id == repo_ctx_cte.c.owner_id,
            repo_ctx_cte.c.sync_scope != "tree_discovery",
        ]
        if sync_id is not None:
            file_join_conditions.append(repo_ctx_cte.c.active_sync_id == sync_id)

        stmt = select(
            repo_ctx_cte,
            f.c.id.label("file_id"),
            f.c.commit_sha.label("file_commit_sha"),
            f.c.path.label("path"),
            f.c.git_mode.label("git_mode"),
            f.c.blob_sha.label("blob_sha"),
            f.c.size_bytes.label("size_bytes"),
            f.c.sanitized_size_bytes.label("sanitized_size_bytes"),
            f.c.sanitized_storage_key.label("sanitized_storage_key"),
            f.c.sanitized_sha256.label("sanitized_sha256"),
            f.c.is_binary.label("is_binary"),
            f.c.is_symlink.label("is_symlink"),
            f.c.is_submodule.label("is_submodule"),
            f.c.encoding.label("encoding"),
            f.c.retrieval_status.label("retrieval_status"),
            f.c.redaction_status.label("redaction_status"),
            f.c.skip_reason.label("skip_reason"),
            f.c.error_code.label("error_code"),
            f.c.redactions_count.label("redactions_count"),
            f.c.redaction_findings.label("redaction_findings"),
            f.c.processed_at.label("processed_at"),
            f.c.created_at.label("created_at"),
            f.c.updated_at.label("updated_at"),
            fc.c.classification_status.label("fc_status"),
            fc.c.primary_language.label("fc_language"),
            fc.c.file_category.label("fc_category"),
            fc.c.is_test.label("fc_is_test"),
            fc.c.is_config.label("fc_is_config"),
            fc.c.is_infrastructure.label("fc_is_infrastructure"),
            fc.c.is_documentation.label("fc_is_documentation"),
            fc.c.is_build.label("fc_is_build"),
            fc.c.is_manifest.label("fc_is_manifest"),
            fc.c.is_generated.label("fc_is_generated"),
            fc.c.detection_method.label("fc_detection_method"),
            fc.c.confidence.label("fc_confidence"),
        ).select_from(
            repo_ctx_cte.outerjoin(
                f,
                and_(*file_join_conditions),
            ).outerjoin(
                fc,
                and_(
                    fc.c.file_id == f.c.id,
                    fc.c.classification_run_id == repo_ctx_cte.c.classification_run_id,
                    fc.c.sync_id == repo_ctx_cte.c.sync_id,
                    fc.c.repository_id == repo_ctx_cte.c.repo_id,
                    fc.c.owner_id == repo_ctx_cte.c.owner_id,
                ),
            )
        )

        row = db.execute(stmt).first()
        if row is None:
            raise GitHubResourceNotFoundError("Registered repository was not found.")
        if sync_id is not None and row.active_sync_id != sync_id:
            raise GitHubSnapshotChangedError(active_sync_id=row.active_sync_id)
        if row.file_id is None or row.sync_id is None:
            raise GitHubResourceNotFoundError("Repository file was not found.")

        findings_raw = (
            list(row.redaction_findings)
            if isinstance(row.redaction_findings, list)
            else []
        )
        return PinnedFileContext(
            repository_id=row.repo_id,
            owner_id=row.owner_id,
            sync_id=row.sync_id,
            commit_sha=str(row.file_commit_sha or row.commit_sha or ""),
            branch=row.branch,
            classification_run_id=row.classification_run_id,
            classifier_version=row.classifier_version,
            file_id=row.file_id,
            path=row.path,
            git_mode=row.git_mode,
            blob_sha=row.blob_sha,
            size_bytes=int(row.size_bytes),
            sanitized_size_bytes=(
                int(row.sanitized_size_bytes)
                if row.sanitized_size_bytes is not None
                else None
            ),
            sanitized_storage_key=row.sanitized_storage_key,
            sanitized_sha256=row.sanitized_sha256,
            is_binary=bool(row.is_binary),
            is_symlink=bool(row.is_symlink),
            is_submodule=bool(row.is_submodule),
            encoding=row.encoding,
            retrieval_status=row.retrieval_status,
            redaction_status=row.redaction_status,
            skip_reason=row.skip_reason,
            error_code=row.error_code,
            redactions_count=int(row.redactions_count or 0),
            redaction_findings=findings_raw,
            processed_at=row.processed_at,
            created_at=row.created_at,
            updated_at=row.updated_at,
            classification=_classification_from_row(row),
        )

    @staticmethod
    def get_file_detail(
        db: Session,
        *,
        owner_id: uuid.UUID,
        repo_id: uuid.UUID,
        file_id: uuid.UUID,
        sync_id: uuid.UUID | None = None,
    ) -> GitHubRepositoryFileDetailResponse:
        ctx = GitHubRepositoryReadService.get_snapshot_pinned_file_context(
            db,
            owner_id=owner_id,
            repo_id=repo_id,
            file_id=file_id,
            sync_id=sync_id,
        )
        findings, truncated = sanitize_redaction_findings(
            ctx.redaction_findings,
            persisted_count=ctx.redactions_count,
        )
        return GitHubRepositoryFileDetailResponse(
            repository_id=ctx.repository_id,
            sync_id=ctx.sync_id,
            commit_sha=ctx.commit_sha,
            branch=ctx.branch,
            classification_run_id=ctx.classification_run_id,
            classifier_version=ctx.classifier_version,
            id=ctx.file_id,
            path=ctx.path,
            git_mode=ctx.git_mode,
            blob_sha=ctx.blob_sha,
            size_bytes=ctx.size_bytes,
            sanitized_size_bytes=ctx.sanitized_size_bytes,
            sanitized_sha256=ctx.sanitized_sha256,
            is_binary=ctx.is_binary,
            is_symlink=ctx.is_symlink,
            is_submodule=ctx.is_submodule,
            encoding=ctx.encoding,
            retrieval_status=ctx.retrieval_status,
            redaction_status=ctx.redaction_status,
            skip_reason=ctx.skip_reason,
            error_code=ctx.error_code,
            has_sanitized_content=compute_has_sanitized_content(ctx),
            redactions_count=ctx.redactions_count,
            redaction_findings=findings,
            redaction_findings_truncated=truncated,
            classification=ctx.classification,
            processed_at=ctx.processed_at,
            created_at=ctx.created_at,
            updated_at=ctx.updated_at,
        )

    @staticmethod
    def get_file_content(
        db: Session,
        *,
        owner_id: uuid.UUID,
        repo_id: uuid.UUID,
        file_id: uuid.UUID,
        storage: LocalStorageBackend,
        content_cap_bytes: int,
        sync_id: uuid.UUID | None = None,
        max_bytes: int | None = None,
    ) -> GitHubRepositoryFileContentResponse:
        if max_bytes is not None and max_bytes < 0:
            raise GitHubFileContentUnavailableError(
                "max_bytes must be a non-negative integer (GITHUB_FILE_CONTENT_UNAVAILABLE)."
            )

        ctx = GitHubRepositoryReadService.get_snapshot_pinned_file_context(
            db,
            owner_id=owner_id,
            repo_id=repo_id,
            file_id=file_id,
            sync_id=sync_id,
        )

        if ctx.retrieval_status != "retrieved":
            raise GitHubFileContentUnavailableError()
        if ctx.redaction_status not in ("clean", "redacted"):
            raise GitHubFileContentUnavailableError()
        if ctx.is_binary or ctx.is_symlink or ctx.is_submodule:
            raise GitHubFileContentUnavailableError()

        lang = ctx.classification.language if ctx.classification is not None else None
        cat = ctx.classification.category if ctx.classification is not None else None

        # Strict verified empty-file fast path (Stage 2B persists no object for 0-byte clean/redacted text)
        if ctx.sanitized_size_bytes == 0:
            if (
                ctx.sanitized_storage_key is not None
                or ctx.sanitized_sha256 != EMPTY_BYTES_SHA256
            ):
                raise GitHubFileContentUnavailableError()
            return GitHubRepositoryFileContentResponse(
                repository_id=ctx.repository_id,
                sync_id=ctx.sync_id,
                commit_sha=ctx.commit_sha,
                file_id=ctx.file_id,
                path=ctx.path,
                encoding=ctx.encoding,
                size_bytes=ctx.size_bytes,
                sanitized_size_bytes=0,
                sanitized_sha256=ctx.sanitized_sha256,
                redaction_status=ctx.redaction_status,
                redactions_count=ctx.redactions_count,
                language=lang,
                category=cat,
                content="",
                returned_bytes=0,
                truncated=False,
            )

        if (
            ctx.sanitized_size_bytes is None
            or ctx.sanitized_size_bytes < 0
            or not ctx.sanitized_storage_key
            or not ctx.sanitized_sha256
        ):
            raise GitHubFileContentUnavailableError()

        expected_prefix = f"github_repos/{ctx.owner_id}/{ctx.repository_id}/"
        if not ctx.sanitized_storage_key.startswith(expected_prefix):
            raise GitHubFileContentUnavailableError()

        effective_max_bytes = (
            content_cap_bytes
            if max_bytes is None
            else min(max_bytes, content_cap_bytes)
        )

        try:
            verified = storage.read_verified_bounded(
                ctx.sanitized_storage_key,
                expected_sha256=ctx.sanitized_sha256,
                max_bytes=effective_max_bytes,
            )
        except StorageError as exc:
            raise GitHubContentUnavailableError() from exc

        content, returned_bytes = decode_sanitized_utf8_strict(
            verified.data,
            truncated=verified.truncated,
        )

        return GitHubRepositoryFileContentResponse(
            repository_id=ctx.repository_id,
            sync_id=ctx.sync_id,
            commit_sha=ctx.commit_sha,
            file_id=ctx.file_id,
            path=ctx.path,
            encoding=ctx.encoding,
            size_bytes=ctx.size_bytes,
            sanitized_size_bytes=ctx.sanitized_size_bytes,
            sanitized_sha256=ctx.sanitized_sha256,
            redaction_status=ctx.redaction_status,
            redactions_count=ctx.redactions_count,
            language=lang,
            category=cat,
            content=content,
            returned_bytes=returned_bytes,
            truncated=verified.truncated,
        )
