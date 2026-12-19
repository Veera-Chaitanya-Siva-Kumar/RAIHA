"""Deterministic parser for .NET (`*.csproj` and `packages.lock.json`)."""

from __future__ import annotations

import re
from typing import Any

from app.github.dependencies.base import (
    DEFAULT_MAX_DEPS_PER_FILE,
    DEFAULT_MAX_EDGES_PER_FILE,
    DEPTH_DIRECT,
    DEPTH_TRANSITIVE,
    DEPTH_UNKNOWN,
    ECOSYSTEM_NUGET,
    EDGE_REQUIRES,
    REL_LOCKFILE_GRAPH,
    REL_MANIFEST_DIRECT,
    SCOPE_BUILD,
    SCOPE_RUNTIME,
    VERSION_LOCKFILE,
    VERSION_MANIFEST_RANGE_ONLY,
    VERSION_PINNED_MANIFEST,
    VERSION_UNAVAILABLE,
    VERSION_UNRESOLVED_VARIABLE,
    DependencyParseError,
    ParsedDependencyEdge,
    ParsedDependencyRecord,
    UnitParseOutput,
    VerifiedArtifactInput,
    clamp_str,
    safe_json_loads,
    safe_xml_fromstring,
    sanitize_requirement_string,
    xml_local_name,
)

_NUGET_RANGE_CHARS_RE = re.compile(r"[\[\]\(\),*]")


def normalize_nuget_name(name: str) -> str:
    return name.strip().lower()


def classify_nuget_version(raw_ver: str | None) -> tuple[str | None, str]:
    if raw_ver is None or not raw_ver.strip():
        return None, VERSION_UNAVAILABLE
    cleaned = raw_ver.strip()
    if "$(" in cleaned:
        return None, VERSION_UNRESOLVED_VARIABLE
    if _NUGET_RANGE_CHARS_RE.search(cleaned):
        return None, VERSION_MANIFEST_RANGE_ONLY
    return clamp_str(cleaned, 128), VERSION_PINNED_MANIFEST


def parse_dotnet_unit(
    *,
    manifests: list[tuple[VerifiedArtifactInput, str]],
    lockfile: VerifiedArtifactInput | None,
    lockfile_text: str | None,
    max_deps: int = DEFAULT_MAX_DEPS_PER_FILE,
    max_edges: int = DEFAULT_MAX_EDGES_PER_FILE,
) -> UnitParseOutput:
    """Parse *.csproj and/or packages.lock.json cleanly and deterministically."""
    warnings: list[str] = []
    partial_reasons: list[str] = []
    manifests_parsed = 0
    lockfiles_parsed = 0

    declared: dict[str, tuple[VerifiedArtifactInput, str, str | None, str, str | None, str]] = {}

    for artifact, text in sorted(manifests, key=lambda pair: pair[0].path):
        if text.strip() == "":
            warnings.append(f"Empty manifest {artifact.path}")
            partial_reasons.append("MANIFEST_EMPTY")
            continue
        try:
            root = safe_xml_fromstring(text, path=artifact.path)
        except DependencyParseError as exc:
            warnings.append(exc.message)
            partial_reasons.append(exc.reason_code)
            continue

        manifests_parsed += 1
        for elem in root.iter():
            if xml_local_name(elem.tag) != "PackageReference":
                continue
            pkg_name = (elem.attrib.get("Include") or elem.attrib.get("Update") or "").strip()
            if not pkg_name:
                continue
            raw_ver: str | None = elem.attrib.get("Version")
            private_assets: str | None = elem.attrib.get("PrivateAssets")
            for child in elem:
                local = xml_local_name(child.tag)
                if local == "Version" and not raw_ver and child.text:
                    raw_ver = child.text.strip()
                elif local == "PrivateAssets" and not private_assets and child.text:
                    private_assets = child.text.strip()

            norm = normalize_nuget_name(pkg_name)
            decl_req = sanitize_requirement_string(raw_ver) if raw_ver else None
            rv, vs = classify_nuget_version(raw_ver)
            scope = SCOPE_BUILD if (private_assets or "").lower() == "all" else SCOPE_RUNTIME
            if norm not in declared:
                declared[norm] = (artifact, pkg_name, decl_req, scope, rv, vs)

    lock_data: dict[str, Any] | None = None
    if lockfile is not None and lockfile_text is not None:
        if lockfile_text.strip() == "":
            warnings.append(f"Empty lockfile {lockfile.path}")
            partial_reasons.append("LOCKFILE_EMPTY")
        else:
            try:
                lock_data = safe_json_loads(lockfile_text, path=lockfile.path)
                lockfiles_parsed = 1
            except DependencyParseError as exc:
                warnings.append(exc.message)
                partial_reasons.append(exc.reason_code)

    if manifests_parsed == 0 and lock_data is None:
        return UnitParseOutput(
            warnings=tuple(sorted(set(warnings))),
            partial_reasons=tuple(sorted(set(partial_reasons))),
        )

    records_by_key: dict[str, ParsedDependencyRecord] = {}
    edges_set: set[tuple[str, str, str]] = set()

    deps_by_tfm = lock_data.get("dependencies") if lock_data else None
    if lockfile is not None and isinstance(deps_by_tfm, dict):
        key_by_tfm_and_norm: dict[tuple[str, str], str] = {}
        edge_candidates: list[tuple[str, str, dict[str, Any]]] = []
        seen_norms: set[str] = set()

        for tfm in sorted(deps_by_tfm.keys()):
            tfm_map = deps_by_tfm.get(tfm)
            if not isinstance(tfm_map, dict):
                continue
            for raw_name in sorted(tfm_map.keys()):
                if len(records_by_key) >= max_deps:
                    partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                    break
                entry = tfm_map.get(raw_name)
                if not isinstance(entry, dict):
                    continue
                entry_type = str(entry.get("type") or "").strip()
                if entry_type.lower() == "project":
                    continue
                norm = normalize_nuget_name(raw_name)
                seen_norms.add(norm)
                resolved_raw = entry.get("resolved")
                resolved_ver = (
                    clamp_str(str(resolved_raw), 128)
                    if isinstance(resolved_raw, str) and resolved_raw.strip()
                    else None
                )
                req_raw = entry.get("requested")
                decl_req = (
                    sanitize_requirement_string(str(req_raw))
                    if isinstance(req_raw, str) and req_raw.strip()
                    else None
                )

                decl_tuple = declared.get(norm)
                if entry_type == "Direct":
                    depth = DEPTH_DIRECT
                elif entry_type == "Transitive":
                    depth = DEPTH_TRANSITIVE
                else:
                    depth = DEPTH_DIRECT if decl_tuple is not None else DEPTH_UNKNOWN

                scope = decl_tuple[3] if decl_tuple is not None else SCOPE_RUNTIME
                if decl_req is None and decl_tuple is not None:
                    decl_req = decl_tuple[2]

                local_key = f"{lockfile.path}|NuGet|{tfm}|{norm}|{resolved_ver or ''}|{scope}"
                key_by_tfm_and_norm[(tfm, norm)] = local_key
                edge_candidates.append((tfm, local_key, entry))
                records_by_key[local_key] = ParsedDependencyRecord(
                    local_key=local_key,
                    ecosystem=ECOSYSTEM_NUGET,
                    package_name=clamp_str(raw_name.strip(), 255) or norm,
                    normalized_name=clamp_str(norm, 255) or norm,
                    declared_requirement=decl_req,
                    resolved_version=resolved_ver,
                    version_source=VERSION_LOCKFILE if resolved_ver else VERSION_UNAVAILABLE,
                    dependency_depth=depth,
                    dependency_scope=scope,
                    relationship_source=REL_LOCKFILE_GRAPH,
                    manifest_path=decl_tuple[0].path if decl_tuple is not None else None,
                    lockfile_path=lockfile.path,
                    manifest_file_id=decl_tuple[0].file_id if decl_tuple is not None else None,
                    lockfile_file_id=lockfile.file_id,
                    extra_metadata={"target_framework": tfm},
                )

        for norm, (artifact, pkg_name, dr, scope, rv, vs) in sorted(declared.items()):
            if norm in seen_norms or len(records_by_key) >= max_deps:
                continue
            local_key = f"{artifact.path}|NuGet|{norm}|unres|{scope}"
            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_NUGET,
                package_name=clamp_str(pkg_name, 255) or norm,
                normalized_name=clamp_str(norm, 255) or norm,
                declared_requirement=dr,
                resolved_version=rv,
                version_source=vs,
                dependency_depth=DEPTH_DIRECT,
                dependency_scope=scope,
                relationship_source=REL_LOCKFILE_GRAPH,
                manifest_path=artifact.path,
                lockfile_path=lockfile.path,
                manifest_file_id=artifact.file_id,
                lockfile_file_id=lockfile.file_id,
            )

        for tfm, parent_key, entry in edge_candidates:
            sub_deps = entry.get("dependencies")
            if not isinstance(sub_deps, dict):
                continue
            for child_name in sorted(sub_deps.keys()):
                if not isinstance(child_name, str) or len(edges_set) >= max_edges:
                    continue
                child_key = key_by_tfm_and_norm.get((tfm, normalize_nuget_name(child_name)))
                if child_key and child_key != parent_key:
                    edges_set.add((parent_key, child_key, EDGE_REQUIRES))

    else:
        if declared:
            partial_reasons.append("DIRECT_ONLY_NO_LOCKFILE")
        for norm, (artifact, pkg_name, dr, scope, rv, vs) in sorted(declared.items()):
            if len(records_by_key) >= max_deps:
                partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                break
            local_key = f"{artifact.path}|NuGet|{norm}|{rv or ''}|{scope}"
            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_NUGET,
                package_name=clamp_str(pkg_name, 255) or norm,
                normalized_name=clamp_str(norm, 255) or norm,
                declared_requirement=dr,
                resolved_version=rv,
                version_source=vs,
                dependency_depth=DEPTH_DIRECT,
                dependency_scope=scope,
                relationship_source=REL_MANIFEST_DIRECT,
                manifest_path=artifact.path,
                lockfile_path=None,
                manifest_file_id=artifact.file_id,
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
