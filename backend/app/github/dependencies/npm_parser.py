"""Deterministic parser for npm (`package.json` and `package-lock.json` v1/v2/v3)."""

from __future__ import annotations

import re
from typing import Any

from app.github.dependencies.base import (
    DEFAULT_MAX_DEPS_PER_FILE,
    DEFAULT_MAX_EDGES_PER_FILE,
    DEPTH_DIRECT,
    DEPTH_TRANSITIVE,
    DEPTH_UNKNOWN,
    ECOSYSTEM_NPM,
    EDGE_DEV_REQUIRES,
    EDGE_OPTIONAL_REQUIRES,
    EDGE_REQUIRES,
    REL_LOCKFILE_GRAPH,
    REL_MANIFEST_DIRECT,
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
    safe_json_loads,
    sanitize_requirement_string,
)

# Strict exact semver (with optional leading `=` only, no ^, ~, >, <, x, *, ||, space)
_EXACT_SEMVER_RE = re.compile(
    r"^=?\s*(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
_RANGE_OR_TAG_RE = re.compile(r"[~^*<>|xX\s]")
_URL_PREFIXES = ("http://", "https://", "git+", "git://", "ssh://", "github:", "file:", "link:", "npm:")

_SCOPE_PRIORITY = {
    SCOPE_RUNTIME: 0,
    SCOPE_OPTIONAL: 1,
    SCOPE_DEV: 2,
}


def normalize_npm_name(name: str) -> str:
    return name.strip().lower()


def classify_npm_declared_spec(spec: str | None) -> tuple[str | None, str]:
    """Classify a declared package.json range without guessing unresolved constraints."""
    if not spec or not spec.strip():
        return None, VERSION_UNAVAILABLE
    cleaned = spec.strip()
    low = cleaned.lower()
    if low.startswith(_URL_PREFIXES) or low.startswith(("workspace:", "portal:", "patch:")):
        return None, VERSION_UNAVAILABLE
    match = _EXACT_SEMVER_RE.match(cleaned)
    if match and not _RANGE_OR_TAG_RE.search(cleaned):
        normalized_ver = cleaned.lstrip("=").strip()
        return clamp_str(normalized_ver, 128), VERSION_PINNED_MANIFEST
    return None, VERSION_MANIFEST_RANGE_ONLY


def _extract_pkg_name_from_lock_path(lock_path: str) -> str | None:
    marker = "node_modules/"
    idx = lock_path.rfind(marker)
    if idx < 0:
        return None
    tail = lock_path[idx + len(marker) :].strip("/")
    return tail or None


def _resolve_v2_child_path(parent_lock_path: str, child_name: str, packages: dict[str, Any]) -> str | None:
    """Resolve Node hoisting from parent package path upward to root `node_modules/`."""
    candidate_bases: list[str] = []
    if parent_lock_path:
        candidate_bases.append(f"{parent_lock_path}/node_modules/{child_name}")
        cur = parent_lock_path
        while "node_modules/" in cur:
            head, _ = cur.rsplit("/node_modules/", 1) if "/node_modules/" in cur else ("", cur)
            candidate_bases.append(f"{head}/node_modules/{child_name}" if head else f"node_modules/{child_name}")
            cur = head
    candidate_bases.append(f"node_modules/{child_name}")
    for cand in candidate_bases:
        if cand in packages:
            return cand
    return None


def _collect_manifest_declarations(
    manifest_data: dict[str, Any],
    warnings: list[str],
) -> dict[str, tuple[str, str | None, str]]:
    """Return normalized_name -> (raw_name, declared_req, highest_priority_scope)."""
    section_map: tuple[tuple[str, str], ...] = (
        ("dependencies", SCOPE_RUNTIME),
        ("optionalDependencies", SCOPE_OPTIONAL),
        ("peerDependencies", SCOPE_OPTIONAL),
        ("devDependencies", SCOPE_DEV),
    )
    declared: dict[str, tuple[str, str | None, str]] = {}
    for section, scope in section_map:
        raw_sec = manifest_data.get(section)
        if raw_sec is None:
            continue
        if not isinstance(raw_sec, dict):
            warnings.append(f"Ignored non-object {section} in package.json")
            continue
        for pkg_name, raw_req in raw_sec.items():
            if not isinstance(pkg_name, str) or not pkg_name.strip():
                continue
            raw_clean = pkg_name.strip()
            norm = normalize_npm_name(raw_clean)
            req_str = sanitize_requirement_string(str(raw_req)) if raw_req is not None else None
            existing = declared.get(norm)
            if existing is None:
                declared[norm] = (raw_clean, req_str, scope)
            else:
                _, prev_req, prev_scope = existing
                if _SCOPE_PRIORITY.get(scope, 99) < _SCOPE_PRIORITY.get(prev_scope, 99):
                    declared[norm] = (raw_clean, req_str or prev_req, scope)
                elif req_str and prev_req and req_str != prev_req:
                    warnings.append(
                        f"Conflicting declarations for npm package '{norm}' across package.json sections"
                    )
    return declared


def parse_npm_unit(
    *,
    manifest: VerifiedArtifactInput | None,
    manifest_text: str | None,
    lockfile: VerifiedArtifactInput | None,
    lockfile_text: str | None,
    max_deps: int = DEFAULT_MAX_DEPS_PER_FILE,
    max_edges: int = DEFAULT_MAX_EDGES_PER_FILE,
) -> UnitParseOutput:
    """Parse package.json and/or package-lock.json (v1, v2, v3) deterministically."""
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

    declared: dict[str, tuple[str, str | None, str]] = {}
    if manifest_data is not None:
        declared = _collect_manifest_declarations(manifest_data, warnings)

    records_by_key: dict[str, ParsedDependencyRecord] = {}
    edges_set: set[tuple[str, str, str]] = set()

    # Branch 1: package-lock.json v2/v3 (`packages` map)
    if lockfile_data is not None and isinstance(lockfile_data.get("packages"), dict):
        packages: dict[str, Any] = lockfile_data["packages"]
        root_entry = packages.get("")
        if not declared and isinstance(root_entry, dict):
            declared = _collect_manifest_declarations(root_entry, warnings)

        prefix = lockfile.path if lockfile else (manifest.path if manifest else "")
        lock_path_to_local_key: dict[str, str] = {}
        ordered_lock_paths = sorted(packages.keys())

        for lock_pkg_path in ordered_lock_paths:
            if not lock_pkg_path or "node_modules/" not in lock_pkg_path:
                continue
            raw_entry = packages.get(lock_pkg_path)
            if not isinstance(raw_entry, dict):
                continue
            if raw_entry.get("link") is True:
                continue

            pkg_name = _extract_pkg_name_from_lock_path(lock_pkg_path)
            if not pkg_name:
                continue
            norm = normalize_npm_name(pkg_name)
            version_raw = raw_entry.get("version")
            resolved_ver = (
                clamp_str(str(version_raw), 128)
                if isinstance(version_raw, str) and version_raw.strip()
                else None
            )
            ver_source = VERSION_LOCKFILE if resolved_ver else VERSION_UNAVAILABLE

            # Top-level node_modules/<pkg> declared at root is direct; nested or undeclared is transitive
            is_top_level = lock_pkg_path == f"node_modules/{pkg_name}"
            decl_tuple = declared.get(norm) if is_top_level else None
            if decl_tuple is not None:
                depth = DEPTH_DIRECT
                _, decl_req, scope = decl_tuple
            else:
                depth = DEPTH_TRANSITIVE
                decl_req = None
                if raw_entry.get("devOptional") is True:
                    scope = SCOPE_OPTIONAL
                elif raw_entry.get("dev") is True:
                    scope = SCOPE_DEV
                elif raw_entry.get("optional") is True:
                    scope = SCOPE_OPTIONAL
                else:
                    scope = SCOPE_RUNTIME

            if len(records_by_key) >= max_deps:
                partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                break

            local_key = f"{prefix}|npm|{lock_pkg_path}|{resolved_ver or ''}|{scope}"
            lock_path_to_local_key[lock_pkg_path] = local_key
            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_NPM,
                package_name=clamp_str(pkg_name, 255) or norm,
                normalized_name=clamp_str(norm, 255) or norm,
                declared_requirement=decl_req,
                resolved_version=resolved_ver,
                version_source=ver_source,
                dependency_depth=depth,
                dependency_scope=scope,
                relationship_source=REL_LOCKFILE_GRAPH,
                manifest_path=manifest.path if (manifest and decl_tuple is not None) else None,
                lockfile_path=lockfile.path if lockfile else None,
                manifest_file_id=manifest.file_id if (manifest and decl_tuple is not None) else None,
                lockfile_file_id=lockfile.file_id if lockfile else None,
                extra_metadata={"lockfile_version": lockfile_data.get("lockfileVersion")},
            )

        # Resolve manifest declarations missing from lockfile (e.g. partial/uninstalled optional or stale manifest)
        manifest_prefix = manifest.path if manifest else prefix
        resolved_direct_norms = {
            rec.normalized_name
            for rec in records_by_key.values()
            if rec.dependency_depth == DEPTH_DIRECT
        }
        for norm, (raw_name, decl_req, scope) in sorted(declared.items()):
            if norm in resolved_direct_norms or len(records_by_key) >= max_deps:
                continue
            warnings.append(f"Declared npm package '{raw_name}' was not resolved in {lockfile.path if lockfile else 'lockfile'}")
            pin_ver, ver_src = classify_npm_declared_spec(decl_req)
            if ver_src == VERSION_PINNED_MANIFEST:
                pin_ver = None
                ver_src = VERSION_UNAVAILABLE
            local_key = f"{manifest_prefix}|npm|unres|{norm}|{scope}"
            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_NPM,
                package_name=clamp_str(raw_name, 255) or norm,
                normalized_name=clamp_str(norm, 255) or norm,
                declared_requirement=decl_req,
                resolved_version=pin_ver,
                version_source=ver_src,
                dependency_depth=DEPTH_DIRECT,
                dependency_scope=scope,
                relationship_source=REL_LOCKFILE_GRAPH,
                manifest_path=manifest.path if manifest else None,
                lockfile_path=lockfile.path if lockfile else None,
                manifest_file_id=manifest.file_id if manifest else None,
                lockfile_file_id=lockfile.file_id if lockfile else None,
            )

        # Build parent -> child edges
        for parent_lock_path in ordered_lock_paths:
            parent_key = lock_path_to_local_key.get(parent_lock_path)
            if not parent_key:
                continue
            raw_entry = packages.get(parent_lock_path)
            if not isinstance(raw_entry, dict):
                continue
            for sec, rel_type in (
                ("dependencies", EDGE_REQUIRES),
                ("optionalDependencies", EDGE_OPTIONAL_REQUIRES),
            ):
                deps_obj = raw_entry.get(sec)
                if not isinstance(deps_obj, dict):
                    continue
                for child_name in sorted(deps_obj.keys()):
                    if not isinstance(child_name, str) or len(edges_set) >= max_edges:
                        continue
                    child_lock_path = _resolve_v2_child_path(parent_lock_path, child_name, packages)
                    child_key = lock_path_to_local_key.get(child_lock_path) if child_lock_path else None
                    if child_key and child_key != parent_key:
                        edges_set.add((parent_key, child_key, rel_type))

    # Branch 2: package-lock.json v1 (`dependencies` recursive tree without `packages`)
    elif lockfile_data is not None and isinstance(lockfile_data.get("dependencies"), dict):
        prefix = lockfile.path if lockfile else (manifest.path if manifest else "")
        top_deps: dict[str, Any] = lockfile_data["dependencies"]
        node_key_by_tree_path: dict[str, str] = {}

        # Iterative BFS traversal prevents recursion stack exhaustion
        queue: list[tuple[str, str, dict[str, Any], bool]] = []
        for pkg_name in sorted(top_deps.keys()):
            if isinstance(top_deps[pkg_name], dict):
                queue.append((pkg_name, pkg_name, top_deps[pkg_name], True))

        while queue:
            tree_path, pkg_name, node, is_root_level = queue.pop(0)
            if len(records_by_key) >= max_deps:
                partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                break
            norm = normalize_npm_name(pkg_name)
            version_raw = node.get("version")
            resolved_ver = (
                clamp_str(str(version_raw), 128)
                if isinstance(version_raw, str) and version_raw.strip()
                else None
            )
            ver_source = VERSION_LOCKFILE if resolved_ver else VERSION_UNAVAILABLE

            decl_tuple = declared.get(norm) if is_root_level else None
            if manifest_data is not None:
                depth = DEPTH_DIRECT if decl_tuple is not None else DEPTH_TRANSITIVE
            else:
                depth = DEPTH_UNKNOWN if is_root_level else DEPTH_TRANSITIVE

            if decl_tuple is not None:
                _, decl_req, scope = decl_tuple
            else:
                decl_req = None
                if node.get("dev") is True:
                    scope = SCOPE_DEV
                elif node.get("optional") is True:
                    scope = SCOPE_OPTIONAL
                else:
                    scope = SCOPE_RUNTIME

            local_key = f"{prefix}|npm|v1|{tree_path}|{resolved_ver or ''}|{scope}"
            node_key_by_tree_path[tree_path] = local_key
            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_NPM,
                package_name=clamp_str(pkg_name, 255) or norm,
                normalized_name=clamp_str(norm, 255) or norm,
                declared_requirement=decl_req,
                resolved_version=resolved_ver,
                version_source=ver_source,
                dependency_depth=depth,
                dependency_scope=scope,
                relationship_source=REL_LOCKFILE_GRAPH,
                manifest_path=manifest.path if (manifest and decl_tuple is not None) else None,
                lockfile_path=lockfile.path if lockfile else None,
                manifest_file_id=manifest.file_id if (manifest and decl_tuple is not None) else None,
                lockfile_file_id=lockfile.file_id if lockfile else None,
                extra_metadata={"lockfile_version": lockfile_data.get("lockfileVersion", 1)},
            )

            nested_deps = node.get("dependencies")
            if isinstance(nested_deps, dict):
                for child_name in sorted(nested_deps.keys()):
                    child_node = nested_deps[child_name]
                    if isinstance(child_node, dict):
                        queue.append((f"{tree_path}>{child_name}", child_name, child_node, False))

        # Wire v1 `requires` edges upward along tree_path -> top-level hoisted fallback
        nodes_to_wire: list[tuple[str, dict[str, Any]]] = []
        wire_q: list[tuple[str, dict[str, Any]]] = [
            (pkg_name, top_deps[pkg_name])
            for pkg_name in sorted(top_deps.keys())
            if isinstance(top_deps[pkg_name], dict)
        ]
        while wire_q:
            tp, node = wire_q.pop(0)
            nodes_to_wire.append((tp, node))
            nested_deps = node.get("dependencies")
            if isinstance(nested_deps, dict):
                for cn in sorted(nested_deps.keys()):
                    if isinstance(nested_deps[cn], dict):
                        wire_q.append((f"{tp}>{cn}", nested_deps[cn]))

        for tp, node in nodes_to_wire:
            parent_key = node_key_by_tree_path.get(tp)
            reqs = node.get("requires")
            if not parent_key or not isinstance(reqs, dict):
                continue
            for req_name in sorted(reqs.keys()):
                if not isinstance(req_name, str) or len(edges_set) >= max_edges:
                    continue
                child_key = None
                parts = tp.split(">")
                for i in range(len(parts), 0, -1):
                    cand_tp = ">".join(parts[:i]) + f">{req_name}"
                    if cand_tp in node_key_by_tree_path:
                        child_key = node_key_by_tree_path[cand_tp]
                        break
                if child_key is None:
                    child_key = node_key_by_tree_path.get(req_name)
                if child_key and child_key != parent_key:
                    rel = EDGE_DEV_REQUIRES if node.get("dev") is True else EDGE_REQUIRES
                    edges_set.add((parent_key, child_key, rel))

    # Branch 3: package.json only (no lockfile or malformed/empty lockfile)
    elif manifest_data is not None:
        if declared:
            partial_reasons.append("DIRECT_ONLY_NO_LOCKFILE")
        manifest_prefix = manifest.path if manifest else "package.json"
        for norm, (raw_name, decl_req, scope) in sorted(declared.items()):
            if len(records_by_key) >= max_deps:
                partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                break
            pin_ver, ver_src = classify_npm_declared_spec(decl_req)
            local_key = f"{manifest_prefix}|npm|manifest|{norm}|{scope}"
            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_NPM,
                package_name=clamp_str(raw_name, 255) or norm,
                normalized_name=clamp_str(norm, 255) or norm,
                declared_requirement=decl_req,
                resolved_version=pin_ver,
                version_source=ver_src,
                dependency_depth=DEPTH_DIRECT,
                dependency_scope=scope,
                relationship_source=REL_MANIFEST_DIRECT,
                manifest_path=manifest.path if manifest else None,
                lockfile_path=None,
                manifest_file_id=manifest.file_id if manifest else None,
                lockfile_file_id=None,
            )

    ordered_deps = tuple(sorted(records_by_key.values(), key=lambda r: r.dependency_key))
    ordered_edges = tuple(
        ParsedDependencyEdge(parent_key=p, child_key=c, relationship_type=t)
        for p, c, t in sorted(edges_set)
    )
    return UnitParseOutput(
        dependencies=ordered_deps,
        edges=ordered_edges,
        manifests_parsed=manifests_parsed,
        lockfiles_parsed=lockfiles_parsed,
        warnings=tuple(sorted(set(warnings))),
        partial_reasons=tuple(sorted(set(partial_reasons))),
    )
