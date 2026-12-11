"""Deterministic DTOs and constants for Stage 2C Repository Source Classification."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

CLASSIFIER_VERSION = "2c.1.0"
BYTE_METRIC_BASIS = "sanitized_utf8_bytes"
HEADER_INSPECT_MAX_BYTES = 8192
MANIFEST_INSPECT_MAX_BYTES = 131_072

CANONICAL_CATEGORIES = frozenset(
    {
        "source",
        "config",
        "infrastructure",
        "test",
        "documentation",
        "build",
        "manifest",
        "data_schema",
        "binary_or_asset",
        "blocked",
        "unclassified",
    }
)

CLASSIFICATION_STATUSES = frozenset(
    {
        "classified",
        "metadata_only",
        "skipped",
        "blocked_or_quarantined",
        "unclassified",
    }
)


@dataclass(frozen=True)
class ClassifiableFileInput:
    """Snapshot file metadata required for Stage 2C deterministic classification."""

    file_id: uuid.UUID
    path: str
    git_mode: str = "100644"
    size_bytes: int = 0
    sanitized_size_bytes: int | None = None
    is_binary: bool = False
    is_symlink: bool = False
    is_submodule: bool = False
    encoding: str | None = None
    retrieval_status: str = "pending"
    redaction_status: str = "not_applicable"
    skip_reason: str | None = None
    sanitized_storage_key: str | None = None
    sanitized_sha256: str | None = None


@dataclass(frozen=True)
class LanguageDetectionResult:
    """Output of deterministic language identification."""

    primary_language: str | None
    detection_method: str
    confidence: str
    is_ambiguous: bool = False


@dataclass(frozen=True)
class CategoryDetectionResult:
    """Output of deterministic category & role identification."""

    file_category: str
    is_test: bool = False
    is_config: bool = False
    is_infrastructure: bool = False
    is_documentation: bool = False
    is_build: bool = False
    is_manifest: bool = False
    is_generated: bool = False


@dataclass(frozen=True)
class FileClassificationResult:
    """Per-file Stage 2C classification output (never holds raw code or secrets)."""

    file_id: uuid.UUID
    path: str
    classification_status: str
    primary_language: str | None
    file_category: str
    is_test: bool
    is_config: bool
    is_infrastructure: bool
    is_documentation: bool
    is_build: bool
    is_manifest: bool
    is_generated: bool
    detection_method: str
    confidence: str
    classifier_version: str
    is_ambiguous: bool = False
    sanitized_size_bytes: int = 0


@dataclass(frozen=True)
class ManifestSignals:
    """Curated, secret-free technology signals parsed from a single manifest."""

    frameworks: tuple[str, ...] = ()
    runtimes: tuple[str, ...] = ()
    build_tools: tuple[str, ...] = ()
    ci_infra: tuple[str, ...] = ()
    partial_reason: str | None = None


@dataclass(frozen=True)
class TechSignalItem:
    """Aggregated deterministic technology detection entry."""

    name: str
    category: str
    confidence: str
    evidence_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "category": self.category,
            "confidence": self.confidence,
            "evidence_count": self.evidence_count,
        }


@dataclass(frozen=True)
class LanguageBreakdownItem:
    """Language composition entry weighted strictly by sanitized UTF-8 bytes."""

    language: str
    files_count: int
    bytes: int
    percentage: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "language": self.language,
            "files_count": self.files_count,
            "bytes": self.bytes,
            "percentage": self.percentage,
        }


@dataclass(frozen=True)
class RepositoryClassificationSummary:
    """Full deterministic snapshot classification result & accounting reconciliation."""

    classifier_version: str
    byte_metric_basis: str
    total_files_evaluated: int
    classified_files_count: int
    metadata_only_files_count: int
    deliberately_skipped_count: int
    blocked_or_quarantined_count: int
    failed_or_unclassified_count: int
    ambiguous_files_count: int
    source_files_count: int
    test_files_count: int
    config_files_count: int
    infra_files_count: int
    doc_files_count: int
    build_files_count: int
    manifest_files_count: int
    generated_files_count: int
    primary_language: str | None
    sanitized_bytes_classified: int
    language_breakdown: list[LanguageBreakdownItem] = field(default_factory=list)
    category_breakdown: dict[str, int] = field(default_factory=dict)
    detected_frameworks: list[TechSignalItem] = field(default_factory=list)
    detected_runtimes: list[TechSignalItem] = field(default_factory=list)
    detected_build_tools: list[TechSignalItem] = field(default_factory=list)
    detected_ci_infra: list[TechSignalItem] = field(default_factory=list)
    partial_reasons: list[str] = field(default_factory=list)
    file_results: list[FileClassificationResult] = field(default_factory=list)
