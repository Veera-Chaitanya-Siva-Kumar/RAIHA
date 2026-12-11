"""Deterministic Stage 2C Repository Source Classification engine."""

from app.github.classifier.category_detector import categorize_file, detect_generated_flag
from app.github.classifier.engine import RepositoryClassificationEngine
from app.github.classifier.language_detector import detect_language
from app.github.classifier.models import (
    BYTE_METRIC_BASIS,
    CANONICAL_CATEGORIES,
    CLASSIFICATION_STATUSES,
    CLASSIFIER_VERSION,
    HEADER_INSPECT_MAX_BYTES,
    MANIFEST_INSPECT_MAX_BYTES,
    CategoryDetectionResult,
    ClassifiableFileInput,
    FileClassificationResult,
    LanguageBreakdownItem,
    LanguageDetectionResult,
    ManifestSignals,
    RepositoryClassificationSummary,
    TechSignalItem,
)
from app.github.classifier.stack_detector import (
    is_manifest_or_stack_file,
    parse_manifest_signals,
)

__all__ = [
    "BYTE_METRIC_BASIS",
    "CANONICAL_CATEGORIES",
    "CLASSIFICATION_STATUSES",
    "CLASSIFIER_VERSION",
    "HEADER_INSPECT_MAX_BYTES",
    "MANIFEST_INSPECT_MAX_BYTES",
    "CategoryDetectionResult",
    "ClassifiableFileInput",
    "FileClassificationResult",
    "LanguageBreakdownItem",
    "LanguageDetectionResult",
    "ManifestSignals",
    "RepositoryClassificationEngine",
    "RepositoryClassificationSummary",
    "TechSignalItem",
    "categorize_file",
    "detect_generated_flag",
    "detect_language",
    "is_manifest_or_stack_file",
    "parse_manifest_signals",
]
