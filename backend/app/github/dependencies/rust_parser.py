"""Deterministic parser for Rust (`Cargo.toml` and `Cargo.lock`)."""

from __future__ import annotations

import re
from typing import Any

from app.github.dependencies.base import (
    DEFAULT_MAX_DEPS_PER_FILE,
    DEFAULT_MAX_EDGES_PER_FILE,
    DEPTH_DIRECT,
    DEPTH_TRANSITIVE,
    DEPTH_UNKNOWN,
    ECOSYSTEM_CARGO,
    EDGE_REQUIRES,
    REL_LOCKFILE_GRAPH,
    REL_MANIFEST_DIRECT,
    SCOPE_BUILD,
    SCOPE_DEV,
    SCOPE_OPTIONAL,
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
    safe_toml_loads,
    sanitize_requirement_string,
)

_CARGO_EXACT_RE = re.compile(r"^=\s*([0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)$")
_CARGO_LOCK_EDGE_RE = re.compile(r"^([A-Za-z0-9_-]+)(?:\s+([^\s(]+))?(?:\s+\(.*\))?$")

_SCOPE_PRIORITY = {
    SCOPE_RUNTIME: 0,
    SCOPE_BUILD: 1,
    SCOPE_OPTIONAL: 2,
    SCOPE_DEV: 3,
}


def normalize_cargo_name(name: str) -> str:
    return name.strip().lower()


def classify_cargo_constraint(spec: str | None) -> tuple[str | None, str]:
    """Cargo bare version numbers imply caret ranges (^); only `=x.y.z` is an exact pin."""
    if not spec or not spec.strip():
        return None, VERSION_UNAVAILABLE
    cleaned = spec.strip()
    if cleaned.startswith(("path:", "git:", "http://", "https://")):
        return None, VERSION_UNAVAILABLE
    m = _CARGO_EXACT_RE.match(cleaned)
    if m:
        return clamp_str(m.group(1), 128), VERSION_PINNED_MANIFEST
    return None, VERSION_MANIFEST_RANGE_ONLY


def _collect_cargo_declarations(
    toml_data: dict[str, Any],
    warnings: list[str],
) -> tuple[set[str], dict[str, tuple[str, str | None, str, str | None, str]]]:
    root_names: set[str] = set()
    pkg_sec = toml_data.get("package")
    if isinstance(pkg_sec, dict) and isinstance(pkg_sec.get("name"), str):
        root_names.add(normalize_cargo_name(pkg_sec["name"]))

    declared: dict[str, tuple[str, str | None, str, str | None, str]] = {}

    def _ingest_table(tbl: Any, default_scope: str) -> None:
        if not isinstance(tbl, dict):
            return
        for alias_name, raw_spec in sorted(tbl.items()):
            if not isinstance(alias_name, str) or not alias_name.strip():
                continue
            crate_name = alias_name.strip()
            scope = default_scope
            if isinstance(raw_spec, str):
                decl_req = sanitize_requirement_string(raw_spec)
                rv, vs = classify_cargo_constraint(decl_req)
            elif isinstance(raw_spec, dict):
                if isinstance(raw_spec.get("package"), str) and raw_spec["package"].strip():
                    crate_name = raw_spec["package"].strip()
                if raw_spec.get("optional") is True and scope == SCOPE_RUNTIME:
                    scope = SCOPE_OPTIONAL
                if isinstance(raw_spec.get("version"), str):
                    decl_req = sanitize_requirement_string(raw_spec["version"])
                    rv, vs = classify_cargo_constraint(decl_req)
                elif isinstance(raw_spec.get("git"), str):
                    decl_req = sanitize_requirement_string(str(raw_spec["git"]))
                    rv, vs = None, VERSION_UNAVAILABLE
                elif isinstance(raw_spec.get("path"), str):
                    decl_req = clamp_str(f"path:{raw_spec['path']}", 255)
                    rv, vs = None, VERSION_UNAVAILABLE
                else:
                    decl_req, rv, vs = None, None, VERSION_UNAVAILABLE
            else:
                decl_req, rv, vs = None, None, VERSION_UNAVAILABLE

            norm = normalize_cargo_name(crate_name)
            existing = declared.get(norm)
            if existing is None:
                declared[norm] = (crate_name, decl_req, scope, rv, vs)
            else:
                _, prev_req, prev_scope, prev_ver, prev_src = existing
                if _SCOPE_PRIORITY.get(scope, 99) < _SCOPE_PRIORITY.get(prev_scope, 99):
                    declared[norm] = (
                        crate_name,
                        decl_req or prev_req,
                        scope,
                        rv or prev_ver,
                        vs if rv else prev_src,
                    )
                elif decl_req and prev_req and decl_req != prev_req:
                    warnings.append(f"Conflicting declarations for Cargo crate '{norm}' in Cargo.toml")

    for sec_name, scope in (
        ("dependencies", SCOPE_RUNTIME),
        ("build-dependencies", SCOPE_BUILD),
        ("dev-dependencies", SCOPE_DEV),
    ):
        _ingest_table(toml_data.get(sec_name), scope)

    targets = toml_data.get("target")
    if isinstance(targets, dict):
        for target_tbl in targets.values():
            if isinstance(target_tbl, dict):
                _ingest_table(target_tbl.get("dependencies"), SCOPE_RUNTIME)
                _ingest_table(target_tbl.get("build-dependencies"), SCOPE_BUILD)
                _ingest_table(target_tbl.get("dev-dependencies"), SCOPE_DEV)

    return root_names, declared


def parse_rust_unit(
    *,
    manifest: VerifiedArtifactInput | None,
    manifest_text: str | None,
    lockfile: VerifiedArtifactInput | None,
    lockfile_text: str | None,
    max_deps: int = DEFAULT_MAX_DEPS_PER_FILE,
    max_edges: int = DEFAULT_MAX_EDGES_PER_FILE,
) -> UnitParseOutput:
    """Parse Cargo.toml and/or Cargo.lock deterministically."""
    warnings: list[str] = []
    partial_reasons: list[str] = []
    manifests_parsed = 0
    lockfiles_parsed = 0

    toml_data: dict[str, Any] | None = None
    lock_data: dict[str, Any] | None = None

    if manifest is not None and manifest_text is not None:
        if manifest_text.strip() == "":
            warnings.append(f"Empty manifest {manifest.path}")
            partial_reasons.append("MANIFEST_EMPTY")
        else:
            try:
                toml_data = safe_toml_loads(manifest_text, path=manifest.path)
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
                lock_data = safe_toml_loads(lockfile_text, path=lockfile.path)
                lockfiles_parsed = 1
            except DependencyParseError as exc:
                warnings.append(exc.message)
                partial_reasons.append(exc.reason_code)

    if toml_data is None and lock_data is None:
        return UnitParseOutput(
            manifests_parsed=manifests_parsed,
            lockfiles_parsed=lockfiles_parsed,
            warnings=tuple(sorted(set(warnings))),
            partial_reasons=tuple(sorted(set(partial_reasons))),
        )

    root_names: set[str] = set()
    declared: dict[str, tuple[str, str | None, str, str | None, str]] = {}
    if toml_data is not None:
        root_names, declared = _collect_cargo_declarations(toml_data, warnings)

    records_by_key: dict[str, ParsedDependencyRecord] = {}
    edges_set: set[tuple[str, str, str]] = set()

    if lock_data is not None and isinstance(lock_data.get("package"), list):
        prefix = lockfile.path if lockfile else "Cargo.lock"
        raw_packages = [p for p in lock_data["package"] if isinstance(p, dict)]

        # Identify external packages and exact (norm_name, version) -> local_key map
        key_by_name_ver: dict[tuple[str, str], str] = {}
        keys_by_name: dict[str, list[str]] = {}
        pkg_tuples: list[tuple[str, dict[str, Any]]] = []

        for pkg in raw_packages:
            raw_name = pkg.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                continue
            norm = normalize_cargo_name(raw_name)
            # Root workspace package without external source is excluded as a dependency node
            if norm in root_names and pkg.get("source") is None:
                continue
            if len(records_by_key) >= max_deps:
                partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                break
            raw_ver = pkg.get("version")
            resolved_ver = (
                clamp_str(str(raw_ver), 128)
                if isinstance(raw_ver, str) and raw_ver.strip()
                else None
            )
            decl_tuple = declared.get(norm)
            if toml_data is not None:
                depth = DEPTH_DIRECT if decl_tuple is not None else DEPTH_TRANSITIVE
            else:
                depth = DEPTH_UNKNOWN

            if decl_tuple is not None:
                _, decl_req, scope, _, _ = decl_tuple
            else:
                decl_req = None
                scope = SCOPE_RUNTIME

            local_key = f"{prefix}|crates.io|{norm}|{resolved_ver or ''}|{scope}"
            if resolved_ver:
                key_by_name_ver[(norm, resolved_ver)] = local_key
            keys_by_name.setdefault(norm, []).append(local_key)
            pkg_tuples.append((local_key, pkg))

            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_CARGO,
                package_name=clamp_str(raw_name, 255) or norm,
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

        # Declared Cargo.toml crates missing from Cargo.lock
        if manifest is not None and toml_data is not None:
            for norm, (cn, dr, scope, rv, vs) in sorted(declared.items()):
                if norm in keys_by_name or len(records_by_key) >= max_deps:
                    continue
                local_key = f"{manifest.path}|crates.io|{norm}|unres|{scope}"
                records_by_key[local_key] = ParsedDependencyRecord(
                    local_key=local_key,
                    ecosystem=ECOSYSTEM_CARGO,
                    package_name=clamp_str(cn, 255) or norm,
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

        for parent_key, pkg in pkg_tuples:
            dep_entries = pkg.get("dependencies")
            if not isinstance(dep_entries, list):
                continue
            for raw_dep in dep_entries:
                if not isinstance(raw_dep, str) or len(edges_set) >= max_edges:
                    continue
                m = _CARGO_LOCK_EDGE_RE.match(raw_dep.strip())
                if not m:
                    continue
                child_norm = normalize_cargo_name(m.group(1))
                child_ver = m.group(2)
                child_key: str | None = None
                if child_ver:
                    child_key = key_by_name_ver.get((child_norm, child_ver))
                if child_key is None:
                    cands = keys_by_name.get(child_norm) or []
                    if len(cands) == 1:
                        child_key = cands[0]
                    elif cands:
                        child_key = sorted(cands)[0]
                if child_key and child_key != parent_key:
                    edges_set.add((parent_key, child_key, EDGE_REQUIRES))

    elif manifest is not None and toml_data is not None:
        if declared:
            partial_reasons.append("DIRECT_ONLY_NO_LOCKFILE")
        for norm, (cn, dr, scope, rv, vs) in sorted(declared.items()):
            if len(records_by_key) >= max_deps:
                partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                break
            local_key = f"{manifest.path}|crates.io|{norm}|{rv or ''}|{scope}"
            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_CARGO,
                package_name=clamp_str(cn, 255) or norm,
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
