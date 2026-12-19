"""Stage 3D Google OSV API client and advisory normalization helpers."""

from app.github.osv.client import AsyncOsvClient, OsvBatchQueryItem
from app.github.osv.normalizer import (
    SUPPORTED_OSV_ECOSYSTEMS,
    NormalizedOsvAdvisory,
    OsvDependencyEligibility,
    compute_cvss_v3_base_score,
    evaluate_dependency_for_osv,
    normalize_osv_advisory,
    sanitize_https_references,
)

__all__ = [
    "AsyncOsvClient",
    "NormalizedOsvAdvisory",
    "OsvBatchQueryItem",
    "OsvDependencyEligibility",
    "SUPPORTED_OSV_ECOSYSTEMS",
    "compute_cvss_v3_base_score",
    "evaluate_dependency_for_osv",
    "normalize_osv_advisory",
    "sanitize_https_references",
]
