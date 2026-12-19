"""Deterministic dependency artifact grouping and multi-ecosystem parser dispatch."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

from app.github.dependencies.base import (
    DEFAULT_MAX_DEPS_PER_FILE,
    DEFAULT_MAX_EDGES_PER_FILE,
    DEFAULT_MAX_LOCKFILE_BYTES,
    DEFAULT_MAX_MANIFEST_BYTES,
    DEFAULT_MAX_TOTAL_DEPS,
    DEFAULT_MAX_TOTAL_EDGES,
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
    decode_strict_utf8,
    get_basename_lower,
    get_dir_prefix,
    read_verified_artifact_bytes,
)
from app.github.dependencies.dotnet_parser import parse_dotnet_unit
from app.github.dependencies.go_parser import parse_go_unit
from app.github.dependencies.jvm_parser import parse_jvm_unit
from app.github.dependencies.npm_parser import parse_npm_unit
from app.github.dependencies.php_parser import parse_php_unit
from app.github.dependencies.python_parser import parse_python_unit
from app.github.dependencies.rust_parser import parse_rust_unit
from app.services.storage_service import StorageBackend

_MANIFEST_NAMES = frozenset(
    {
        "package.json",
        "pyproject.toml",
        "cargo.toml",
        "composer.json",
        "go.mod",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
    }
)

_LOCKFILE_NAMES = frozenset(
    {
        "package-lock.json",
        "poetry.lock",
        "cargo.lock",
        "composer.lock",
        "go.sum",
        "gradle.lockfile",
        "packages.lock.json",
    }
)


def is_dependency_manifest(path: str) -> bool:
    base = get_basename_lower(path)
    if base in _MANIFEST_NAMES:
        return True
    if base.startswith("requirements") and base.endswith(".txt"):
        return True
    if base.endswith(".csproj"):
        return True
    return False


def is_dependency_lockfile(path: str) -> bool:
    return get_basename_lower(path) in _LOCKFILE_NAMES


def is_dependency_artifact(path: str) -> bool:
    return is_dependency_manifest(path) or is_dependency_lockfile(path)


def _artifact_ecosystem(path: str) -> str | None:
    base = get_basename_lower(path)
    if base in ("package.json", "package-lock.json"):
        return ECOSYSTEM_NPM
    if base in ("pyproject.toml", "poetry.lock") or (
        base.startswith("requirements") and base.endswith(".txt")
    ):
        return ECOSYSTEM_PYPI
    if base in ("cargo.toml", "cargo.lock"):
        return ECOSYSTEM_CARGO
    if base in ("composer.json", "composer.lock"):
        return ECOSYSTEM_COMPOSER
    if base in ("go.mod", "go.sum"):
        return ECOSYSTEM_GO
    if base in ("pom.xml", "build.gradle", "build.gradle.kts", "gradle.lockfile"):
        return ECOSYSTEM_MAVEN
    if base.endswith(".csproj") or base == "packages.lock.json":
        return ECOSYSTEM_NUGET
    return None


@dataclass(frozen=True, slots=True)
class ArtifactDirectoryUnit:
    """Manifest and lockfile artifacts grouped deterministically by (dir_prefix, ecosystem)."""

    dir_prefix: str
    ecosystem: str
    manifests: tuple[VerifiedArtifactInput, ...]
    lockfile: VerifiedArtifactInput | None


def _read_decoded_text(
    artifact: VerifiedArtifactInput,
    *,
    storage: StorageBackend | None,
    max_bytes: int,
    warnings: list[str],
    partial_reasons: list[str],
) -> str | None:
    try:
        raw = read_verified_artifact_bytes(artifact, storage=storage, max_bytes=max_bytes)
        if raw is None:
            warnings.append(f"Skipped unretrieved or quarantined artifact {artifact.path}")
            partial_reasons.append("ARTIFACT_NOT_RETRIEVED")
            return None
        return decode_strict_utf8(raw, max_bytes=max_bytes, path=artifact.path)
    except DependencyParseError as exc:
        warnings.append(exc.message)
        partial_reasons.append(exc.reason_code)
        return None


def parse_repository_dependencies(
    artifacts: Iterable[VerifiedArtifactInput],
    *,
    storage: StorageBackend | None = None,
    max_manifest_bytes: int = DEFAULT_MAX_MANIFEST_BYTES,
    max_lockfile_bytes: int = DEFAULT_MAX_LOCKFILE_BYTES,
    max_deps_per_unit: int = DEFAULT_MAX_DEPS_PER_FILE,
    max_edges_per_unit: int = DEFAULT_MAX_EDGES_PER_FILE,
    max_total_deps: int = DEFAULT_MAX_TOTAL_DEPS,
    max_total_edges: int = DEFAULT_MAX_TOTAL_EDGES,
    analyzer_version: str = DEPENDENCY_ANALYZER_VERSION,
) -> DependencyParseResult:
    """Deterministically group and parse verified dependency artifacts without external I/O."""
    ordered_artifacts = sorted(
        (a for a in artifacts if is_dependency_artifact(a.path)),
        key=lambda a: a.path,
    )

    manifests_discovered = sum(1 for a in ordered_artifacts if is_dependency_manifest(a.path))
    lockfiles_discovered = sum(1 for a in ordered_artifacts if is_dependency_lockfile(a.path))

    grouped_manifests: dict[tuple[str, str], list[VerifiedArtifactInput]] = defaultdict(list)
    grouped_lockfiles: dict[tuple[str, str], VerifiedArtifactInput] = {}

    for art in ordered_artifacts:
        eco = _artifact_ecosystem(art.path)
        if eco is None:
            continue
        key = (get_dir_prefix(art.path), eco)
        if is_dependency_lockfile(art.path):
            if key not in grouped_lockfiles:
                grouped_lockfiles[key] = art
        else:
            grouped_manifests[key].append(art)

    all_unit_keys = sorted(set(grouped_manifests.keys()) | set(grouped_lockfiles.keys()))

    all_deps_by_key: dict[str, ParsedDependencyRecord] = {}
    all_edges_set: set[tuple[str, str, str]] = set()
    warnings: list[str] = []
    partial_reasons: list[str] = []
    manifests_parsed = 0
    lockfiles_parsed = 0
    ecosystems_seen: set[str] = set()

    for dir_prefix, eco in all_unit_keys:
        unit_manifests = grouped_manifests.get((dir_prefix, eco), [])
        unit_lock = grouped_lockfiles.get((dir_prefix, eco))

        decoded_manifests: list[tuple[VerifiedArtifactInput, str]] = []
        for m_art in unit_manifests:
            txt = _read_decoded_text(
                m_art,
                storage=storage,
                max_bytes=max_manifest_bytes,
                warnings=warnings,
                partial_reasons=partial_reasons,
            )
            if txt is not None:
                decoded_manifests.append((m_art, txt))

        lock_text: str | None = None
        if unit_lock is not None:
            lock_text = _read_decoded_text(
                unit_lock,
                storage=storage,
                max_bytes=max_lockfile_bytes,
                warnings=warnings,
                partial_reasons=partial_reasons,
            )

        if not decoded_manifests and lock_text is None:
            continue

        unit_out: UnitParseOutput
        if eco == ECOSYSTEM_NPM:
            m_art, m_txt = decoded_manifests[0] if decoded_manifests else (None, None)
            unit_out = parse_npm_unit(
                manifest=m_art,
                manifest_text=m_txt,
                lockfile=unit_lock,
                lockfile_text=lock_text,
                max_deps=max_deps_per_unit,
                max_edges=max_edges_per_unit,
            )
        elif eco == ECOSYSTEM_PYPI:
            unit_out = parse_python_unit(
                manifests=decoded_manifests,
                lockfile=unit_lock,
                lockfile_text=lock_text,
                max_deps=max_deps_per_unit,
                max_edges=max_edges_per_unit,
            )
        elif eco == ECOSYSTEM_CARGO:
            m_art, m_txt = decoded_manifests[0] if decoded_manifests else (None, None)
            unit_out = parse_rust_unit(
                manifest=m_art,
                manifest_text=m_txt,
                lockfile=unit_lock,
                lockfile_text=lock_text,
                max_deps=max_deps_per_unit,
                max_edges=max_edges_per_unit,
            )
        elif eco == ECOSYSTEM_COMPOSER:
            m_art, m_txt = decoded_manifests[0] if decoded_manifests else (None, None)
            unit_out = parse_php_unit(
                manifest=m_art,
                manifest_text=m_txt,
                lockfile=unit_lock,
                lockfile_text=lock_text,
                max_deps=max_deps_per_unit,
                max_edges=max_edges_per_unit,
            )
        elif eco == ECOSYSTEM_GO:
            m_art, m_txt = decoded_manifests[0] if decoded_manifests else (None, None)
            unit_out = parse_go_unit(
                manifest=m_art,
                manifest_text=m_txt,
                lockfile=unit_lock,
                lockfile_text=lock_text,
                max_deps=max_deps_per_unit,
            )
        elif eco == ECOSYSTEM_MAVEN:
            unit_out = parse_jvm_unit(
                manifests=decoded_manifests,
                lockfile=unit_lock,
                lockfile_text=lock_text,
                max_deps=max_deps_per_unit,
            )
        elif eco == ECOSYSTEM_NUGET:
            unit_out = parse_dotnet_unit(
                manifests=decoded_manifests,
                lockfile=unit_lock,
                lockfile_text=lock_text,
                max_deps=max_deps_per_unit,
                max_edges=max_edges_per_unit,
            )
        else:
            continue

        manifests_parsed += unit_out.manifests_parsed
        lockfiles_parsed += unit_out.lockfiles_parsed
        warnings.extend(unit_out.warnings)
        partial_reasons.extend(unit_out.partial_reasons)

        if unit_out.dependencies or unit_out.manifests_parsed > 0 or unit_out.lockfiles_parsed > 0:
            ecosystems_seen.add(eco)

        local_to_dep_key: dict[str, str] = {}
        for dep in unit_out.dependencies:
            local_to_dep_key[dep.local_key] = dep.dependency_key
            if len(all_deps_by_key) >= max_total_deps:
                partial_reasons.append("TOTAL_DEPENDENCY_CAP_REACHED")
                break
            all_deps_by_key[dep.dependency_key] = dep

        for edge in unit_out.edges:
            if len(all_edges_set) >= max_total_edges:
                partial_reasons.append("TOTAL_EDGE_CAP_REACHED")
                break
            # Keep edge only when both endpoint keys survived global capping
            parent_dep_key = local_to_dep_key.get(edge.parent_key)
            child_dep_key = local_to_dep_key.get(edge.child_key)
            if (
                parent_dep_key
                and child_dep_key
                and parent_dep_key != child_dep_key
                and parent_dep_key in all_deps_by_key
                and child_dep_key in all_deps_by_key
            ):
                all_edges_set.add((parent_dep_key, child_dep_key, edge.relationship_type))

    ordered_deps = tuple(sorted(all_deps_by_key.values(), key=lambda r: r.dependency_key))
    ordered_edges = tuple(
        ParsedDependencyEdge(parent_key=p, child_key=c, relationship_type=t)
        for p, c, t in sorted(all_edges_set)
    )
    return DependencyParseResult(
        analyzer_version=analyzer_version,
        dependencies=ordered_deps,
        edges=ordered_edges,
        manifests_discovered=manifests_discovered,
        manifests_parsed=manifests_parsed,
        lockfiles_discovered=lockfiles_discovered,
        lockfiles_parsed=lockfiles_parsed,
        ecosystems_detected=tuple(sorted(ecosystems_seen)),
        has_lockfile_coverage=lockfiles_parsed > 0,
        warnings=tuple(sorted(set(warnings))),
        partial_reasons=tuple(sorted(set(partial_reasons))),
    )
