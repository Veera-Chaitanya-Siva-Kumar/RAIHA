"""Deterministic Stage 3B non-executing dependency parsers."""

from app.github.dependencies.base import (
    DEPENDENCY_ANALYZER_VERSION,
    ECOSYSTEM_CARGO,
    ECOSYSTEM_COMPOSER,
    ECOSYSTEM_GO,
    ECOSYSTEM_MAVEN,
    ECOSYSTEM_NPM,
    ECOSYSTEM_NUGET,
    ECOSYSTEM_PYPI,
    DependencyParseError,
    DependencyParseResult,
    ParsedDependencyEdge,
    ParsedDependencyRecord,
    UnitParseOutput,
    VerifiedArtifactInput,
)
from app.github.dependencies.registry import (
    is_dependency_artifact,
    is_dependency_lockfile,
    is_dependency_manifest,
    parse_repository_dependencies,
)

__all__ = [
    "DEPENDENCY_ANALYZER_VERSION",
    "ECOSYSTEM_CARGO",
    "ECOSYSTEM_COMPOSER",
    "ECOSYSTEM_GO",
    "ECOSYSTEM_MAVEN",
    "ECOSYSTEM_NPM",
    "ECOSYSTEM_NUGET",
    "ECOSYSTEM_PYPI",
    "DependencyParseError",
    "DependencyParseResult",
    "ParsedDependencyEdge",
    "ParsedDependencyRecord",
    "UnitParseOutput",
    "VerifiedArtifactInput",
    "is_dependency_artifact",
    "is_dependency_lockfile",
    "is_dependency_manifest",
    "parse_repository_dependencies",
]
