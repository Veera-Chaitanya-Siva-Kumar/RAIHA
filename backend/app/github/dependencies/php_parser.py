"""Deterministic parser for PHP Composer (`composer.json` and `composer.lock`)."""

from __future__ import annotations

import re
from typing import Any

from app.github.dependencies.base import (
    DEFAULT_MAX_DEPS_PER_FILE,
    DEFAULT_MAX_EDGES_PER_FILE,
    DEPTH_DIRECT,
    DEPTH_TRANSITIVE,
    DEPTH_UNKNOWN,
    ECOSYSTEM_COMPOSER,
    EDGE_REQUIRES,
    REL_LOCKFILE_GRAPH,
    REL_MANIFEST_DIRECT,
    SCOPE_DEV,
    SCOPE_RUNTIME,
    VERSION_LOCKFILE,
    VERSION_MANIFEST_RANGE_ONLY,
    VERSION_PINNED_MANIFEST,
    VERSION_UNAVAILABLE,
    DependencyParseError,
    ParsedDependencyEdge,
    ParsedDependencyRecord,
    UnitParseOutput,
    VerifiedArtifactInput,
    clamp_str,
    safe_json_loads,
    sanitize_requirement_string,
)

_EXACT_COMPOSER_VER_RE = re.compile(r"^v?(\d+\.\d+(?:\.\d+)?(?:\.\d+)?(?:-[0-9A-Za-z.-]+)?)$")
_PLATFORM_EXACT = frozenset({"php", "php-64bit", "php-ipv6", "php-zts", "hhvm", "composer-plugin-api", "composer-runtime-api"})


def normalize_composer_name(name: str) -> str:
    return name.strip().lower()


def is_composer_platform_package(name_lower: str) -> bool:
    return (
        name_lower in _PLATFORM_EXACT
        or name_lower.startswith(("ext-", "lib-", "php-"))
    )


def classify_composer_constraint(spec: str | None) -> tuple[str | None, str]:
    if not spec or not spec.strip():
        return None, VERSION_UNAVAILABLE
    cleaned = spec.strip()
    low = cleaned.lower()
    if low.startswith("dev-") or low.endswith("-dev"):
        return None, VERSION_UNAVAILABLE
    if any(ch in cleaned for ch in ("^", "~", ">", "<", "*", "|", ",", " ", "@")):
        return None, VERSION_MANIFEST_RANGE_ONLY
    m = _EXACT_COMPOSER_VER_RE.match(cleaned)
    if m:
        return clamp_str(m.group(1), 128), VERSION_PINNED_MANIFEST
    return None, VERSION_MANIFEST_RANGE_ONLY


def _collect_composer_declarations(
    data: dict[str, Any],
    warnings: list[str],
) -> dict[str, tuple[str, str | None, str, str | None, str]]:
    declared: dict[str, tuple[str, str | None, str, str | None, str]] = {}
    for section, scope in (("require", SCOPE_RUNTIME), ("require-dev", SCOPE_DEV)):
        sec_obj = data.get(section)
        if sec_obj is None:
            continue
        if not isinstance(sec_obj, dict):
            warnings.append(f"Ignored non-object {section} in composer.json")
            continue
        for raw_name, raw_req in sorted(sec_obj.items()):
            if not isinstance(raw_name, str) or not raw_name.strip():
                continue
            norm = normalize_composer_name(raw_name)
            if is_composer_platform_package(norm):
                continue
            decl_req = sanitize_requirement_string(str(raw_req)) if raw_req is not None else None
            rv, vs = classify_composer_constraint(decl_req)
            if norm not in declared:
                declared[norm] = (raw_name.strip(), decl_req, scope, rv, vs)
            else:
                _, prev_req, prev_scope, _, _ = declared[norm]
                if prev_scope == SCOPE_DEV and scope == SCOPE_RUNTIME:
                    declared[norm] = (raw_name.strip(), decl_req or prev_req, scope, rv, vs)
                    warnings.append(f"Conflicting declarations for Composer package '{norm}' across require/require-dev")
    return declared


def parse_php_unit(
    *,
    manifest: VerifiedArtifactInput | None,
    manifest_text: str | None,
    lockfile: VerifiedArtifactInput | None,
    lockfile_text: str | None,
    max_deps: int = DEFAULT_MAX_DEPS_PER_FILE,
    max_edges: int = DEFAULT_MAX_EDGES_PER_FILE,
) -> UnitParseOutput:
    """Parse composer.json and/or composer.lock deterministically."""
    warnings: list[str] = []
    partial_reasons: list[str] = []
    manifests_parsed = 0
    lockfiles_parsed = 0

    manifest_data: dict[str, Any] | None = None
    lockfile_data: dict[str, Any] | None = None

    if manifest is not None and manifest_text is not None:
        if manifest_text.strip() == "":
            warnings.append(f"Empty manifest {manifest.path}")
            partial_reasons.append("MANIFEST_EMPTY")
        else:
            try:
                manifest_data = safe_json_loads(manifest_text, path=manifest.path)
                manifests_parsed = 1
            except DependencyParseError as exc:
                warnings.append(exc.message)
                partial_reasons.append(exc.reason_code)

    if lockfile is not None and lockfile_text is not None:
        if lockfile_text.strip() == "":
            warnings.append(f"Empty lockfile {lockfile.path}")
            partial_reasons.append("LOCKFILE_EMPTY")
        else:
            try:
                lockfile_data = safe_json_loads(lockfile_text, path=lockfile.path)
                lockfiles_parsed = 1
            except DependencyParseError as exc:
                warnings.append(exc.message)
                partial_reasons.append(exc.reason_code)

    if manifest_data is None and lockfile_data is None:
        return UnitParseOutput(
            manifests_parsed=manifests_parsed,
            lockfiles_parsed=lockfiles_parsed,
            warnings=tuple(sorted(set(warnings))),
            partial_reasons=tuple(sorted(set(partial_reasons))),
        )

    declared: dict[str, tuple[str, str | None, str, str | None, str]] = {}
    if manifest_data is not None:
        declared = _collect_composer_declarations(manifest_data, warnings)

    records_by_key: dict[str, ParsedDependencyRecord] = {}
    edges_set: set[tuple[str, str, str]] = set()

    if lockfile_data is not None and (
        isinstance(lockfile_data.get("packages"), list)
        or isinstance(lockfile_data.get("packages-dev"), list)
    ):
        prefix = lockfile.path if lockfile else "composer.lock"
        key_by_norm: dict[str, str] = {}
        lock_entries: list[tuple[str, dict[str, Any]]] = []

        for sec_name, lock_scope in (("packages", SCOPE_RUNTIME), ("packages-dev", SCOPE_DEV)):
            pkg_list = lockfile_data.get(sec_name)
            if not isinstance(pkg_list, list):
                continue
            for item in pkg_list:
                if not isinstance(item, dict):
                    continue
                if len(records_by_key) >= max_deps:
                    partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                    break
                raw_name = item.get("name")
                if not isinstance(raw_name, str) or not raw_name.strip():
                    continue
                norm = normalize_composer_name(raw_name)
                if is_composer_platform_package(norm):
                    continue
                raw_ver = item.get("version")
                resolved_ver = (
                    clamp_str(str(raw_ver), 128)
                    if isinstance(raw_ver, str) and raw_ver.strip()
                    else None
                )
                decl_tuple = declared.get(norm)
                if manifest_data is not None:
                    depth = DEPTH_DIRECT if decl_tuple is not None else DEPTH_TRANSITIVE
                else:
                    depth = DEPTH_UNKNOWN

                if decl_tuple is not None:
                    _, decl_req, scope, _, _ = decl_tuple
                else:
                    decl_req = None
                    scope = lock_scope

                local_key = f"{prefix}|Packagist|{norm}|{resolved_ver or ''}|{scope}"
                key_by_norm[norm] = local_key
                lock_entries.append((local_key, item))
                records_by_key[local_key] = ParsedDependencyRecord(
                    local_key=local_key,
                    ecosystem=ECOSYSTEM_COMPOSER,
                    package_name=clamp_str(raw_name.strip(), 255) or norm,
                    normalized_name=clamp_str(norm, 255) or norm,
                    declared_requirement=decl_req,
                    resolved_version=resolved_ver,
                    version_source=VERSION_LOCKFILE if resolved_ver else VERSION_UNAVAILABLE,
                    dependency_depth=depth,
                    dependency_scope=scope,
                    relationship_source=REL_LOCKFILE_GRAPH,
                    manifest_path=manifest.path if (manifest and decl_tuple is not None) else None,
                    lockfile_path=lockfile.path if lockfile else None,
                    manifest_file_id=manifest.file_id if (manifest and decl_tuple is not None) else None,
                    lockfile_file_id=lockfile.file_id if lockfile else None,
                )

        if manifest is not None and manifest_data is not None:
            for norm, (rn, dr, scope, rv, vs) in sorted(declared.items()):
                if norm in key_by_norm or len(records_by_key) >= max_deps:
                    continue
                local_key = f"{manifest.path}|Packagist|{norm}|unres|{scope}"
                records_by_key[local_key] = ParsedDependencyRecord(
                    local_key=local_key,
                    ecosystem=ECOSYSTEM_COMPOSER,
                    package_name=clamp_str(rn, 255) or norm,
                    normalized_name=clamp_str(norm, 255) or norm,
                    declared_requirement=dr,
                    resolved_version=rv,
                    version_source=vs,
                    dependency_depth=DEPTH_DIRECT,
                    dependency_scope=scope,
                    relationship_source=REL_LOCKFILE_GRAPH,
                    manifest_path=manifest.path,
                    lockfile_path=lockfile.path if lockfile else None,
                    manifest_file_id=manifest.file_id,
                    lockfile_file_id=lockfile.file_id if lockfile else None,
                )

        for parent_key, item in lock_entries:
            reqs = item.get("require")
            if not isinstance(reqs, dict):
                continue
            for child_name in sorted(reqs.keys()):
                if not isinstance(child_name, str) or len(edges_set) >= max_edges:
                    continue
                child_norm = normalize_composer_name(child_name)
                if is_composer_platform_package(child_norm):
                    continue
                child_key = key_by_norm.get(child_norm)
                if child_key and child_key != parent_key:
                    edges_set.add((parent_key, child_key, EDGE_REQUIRES))

    elif manifest is not None and manifest_data is not None:
        if declared:
            partial_reasons.append("DIRECT_ONLY_NO_LOCKFILE")
        for norm, (rn, dr, scope, rv, vs) in sorted(declared.items()):
            if len(records_by_key) >= max_deps:
                partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                break
            local_key = f"{manifest.path}|Packagist|{norm}|{rv or ''}|{scope}"
            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_COMPOSER,
                package_name=clamp_str(rn, 255) or norm,
                normalized_name=clamp_str(norm, 255) or norm,
                declared_requirement=dr,
                resolved_version=rv,
                version_source=vs,
                dependency_depth=DEPTH_DIRECT,
                dependency_scope=scope,
                relationship_source=REL_MANIFEST_DIRECT,
                manifest_path=manifest.path,
                lockfile_path=None,
                manifest_file_id=manifest.file_id,
                lockfile_file_id=None,
            )

    return UnitParseOutput(
        dependencies=tuple(sorted(records_by_key.values(), key=lambda r: r.dependency_key)),
        edges=tuple(
            ParsedDependencyEdge(parent_key=p, child_key=c, relationship_type=t)
            for p, c, t in sorted(edges_set)
        ),
        manifests_parsed=manifests_parsed,
        lockfiles_parsed=lockfiles_parsed,
        warnings=tuple(sorted(set(warnings))),
        partial_reasons=tuple(sorted(set(partial_reasons))),
    )
