"""Deterministic parser for Python (`requirements*.txt`, `pyproject.toml`, `poetry.lock`)."""

from __future__ import annotations

import posixpath
import re
from typing import Any

from app.github.dependencies.base import (
    DEFAULT_MAX_DEPS_PER_FILE,
    DEFAULT_MAX_EDGES_PER_FILE,
    DEPTH_DIRECT,
    DEPTH_TRANSITIVE,
    DEPTH_UNKNOWN,
    ECOSYSTEM_PYPI,
    EDGE_DEV_REQUIRES,
    EDGE_OPTIONAL_REQUIRES,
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

_PEP503_SEP_RE = re.compile(r"[-_.]+")
_PEP508_NAME_RE = re.compile(r"^\s*([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)")
_EXACT_PEP440_PIN_RE = re.compile(r"^===?\s*([A-Za-z0-9.+!_-]+)$")
_EXACT_BARE_VER_RE = re.compile(r"^v?(\d+(?:\.\d+)*(?:[A-Za-z0-9.+_-]*)?)$")

_SCOPE_PRIORITY = {
    SCOPE_RUNTIME: 0,
    SCOPE_BUILD: 1,
    SCOPE_OPTIONAL: 2,
    SCOPE_DEV: 3,
}


def normalize_pypi_name(name: str) -> str:
    return _PEP503_SEP_RE.sub("-", name.strip()).lower()


def _infer_requirements_scope(path: str) -> str:
    base = posixpath.basename(path.lower())
    if "dev" in base or "test" in base or "lint" in base:
        return SCOPE_DEV
    if "doc" in base:
        return SCOPE_OPTIONAL
    return SCOPE_RUNTIME


def _classify_pep508_constraint(spec: str | None) -> tuple[str | None, str]:
    if not spec or not spec.strip():
        return None, VERSION_UNAVAILABLE
    cleaned = spec.strip()
    low = cleaned.lower()
    if "://" in low or low.startswith("@"):
        return None, VERSION_UNAVAILABLE
    if "," in cleaned or "*" in cleaned:
        return None, VERSION_MANIFEST_RANGE_ONLY
    m = _EXACT_PEP440_PIN_RE.match(cleaned)
    if m:
        ver = m.group(1)
        if "*" not in ver:
            return clamp_str(ver, 128), VERSION_PINNED_MANIFEST
    return None, VERSION_MANIFEST_RANGE_ONLY


def _classify_poetry_constraint(spec: str | None) -> tuple[str | None, str]:
    if not spec or not spec.strip():
        return None, VERSION_UNAVAILABLE
    cleaned = spec.strip()
    if any(ch in cleaned for ch in ("^", "~", ">", "<", "*", "!", ",", "|", " ")):
        return None, VERSION_MANIFEST_RANGE_ONLY
    if cleaned.startswith("=="):
        ver = cleaned[2:].strip()
        if ver and "*" not in ver:
            return clamp_str(ver, 128), VERSION_PINNED_MANIFEST
        return None, VERSION_MANIFEST_RANGE_ONLY
    if cleaned.startswith("="):
        ver = cleaned[1:].strip()
        return (clamp_str(ver, 128), VERSION_PINNED_MANIFEST) if ver else (None, VERSION_UNAVAILABLE)
    if _EXACT_BARE_VER_RE.match(cleaned):
        return clamp_str(cleaned, 128), VERSION_PINNED_MANIFEST
    return None, VERSION_MANIFEST_RANGE_ONLY


def _parse_pep508_line(raw_spec: str) -> tuple[str, str, str | None, str | None] | None:
    """Return (raw_name, normalized_name, declared_req, env_markers) or None."""
    no_markers = raw_spec.split(";", 1)
    main_part = no_markers[0].strip()
    markers = no_markers[1].strip() if len(no_markers) > 1 and no_markers[1].strip() else None
    if not main_part:
        return None

    m = _PEP508_NAME_RE.match(main_part)
    if not m:
        return None
    raw_name = m.group(1)
    norm_name = normalize_pypi_name(raw_name)
    rest = main_part[m.end() :].strip()

    # Strip optional [extras] before specifier
    if rest.startswith("["):
        close_idx = rest.find("]")
        if close_idx >= 0:
            rest = rest[close_idx + 1 :].strip()

    if rest.startswith("@"):
        rest_clean = sanitize_requirement_string(rest)
    else:
        rest_clean = sanitize_requirement_string(rest) if rest else None

    return raw_name, norm_name, rest_clean, markers


def _parse_requirements_txt_content(
    manifest: VerifiedArtifactInput,
    text: str,
    warnings: list[str],
    max_deps: int,
) -> list[tuple[str, str, str | None, str, str | None, str | None]]:
    """Return list of (raw_name, norm_name, declared_req, scope, resolved_ver, ver_source)."""
    scope = _infer_requirements_scope(manifest.path)
    out: list[tuple[str, str, str | None, str, str | None, str | None]] = []

    raw_lines = text.splitlines()
    logical_lines: list[str] = []
    buf = ""
    for line in raw_lines:
        stripped = line.rstrip()
        if stripped.endswith("\\"):
            buf += stripped[:-1] + " "
            continue
        logical_lines.append(buf + line)
        buf = ""
    if buf:
        logical_lines.append(buf)

    for raw_line in logical_lines:
        if len(out) >= max_deps:
            break
        # Strip `#` comment unless immediately inside URL fragment
        line = re.sub(r"(?:^|\s)#.*$", "", raw_line).strip()
        if not line:
            continue
        if line.startswith(("-r ", "--requirement", "-c ", "--constraint")):
            warnings.append(f"Skipped unsupported include directive in {manifest.path}")
            continue
        if line.startswith(("-", "--")):
            continue
        if "://" in line and "@" not in line.split("://", 1)[0]:
            warnings.append(f"Skipped direct URL requirement without package name in {manifest.path}")
            continue

        parsed = _parse_pep508_line(line)
        if parsed is None:
            continue
        raw_name, norm_name, decl_req, _ = parsed
        resolved_ver, ver_src = _classify_pep508_constraint(decl_req)
        out.append((raw_name, norm_name, decl_req, scope, resolved_ver, ver_src))
    return out


def _collect_pyproject_declarations(
    data: dict[str, Any],
    warnings: list[str],
) -> dict[str, tuple[str, str | None, str, str | None, str]]:
    """Return norm_name -> (raw_name, declared_req, scope, resolved_ver, ver_source)."""
    declared: dict[str, tuple[str, str | None, str, str | None, str]] = {}

    def _record(
        raw_name: str,
        norm_name: str,
        decl_req: str | None,
        scope: str,
        resolved_ver: str | None,
        ver_src: str,
    ) -> None:
        if norm_name == "python":
            return
        existing = declared.get(norm_name)
        if existing is None:
            declared[norm_name] = (raw_name, decl_req, scope, resolved_ver, ver_src)
        else:
            _, prev_req, prev_scope, prev_ver, prev_src = existing
            if _SCOPE_PRIORITY.get(scope, 99) < _SCOPE_PRIORITY.get(prev_scope, 99):
                declared[norm_name] = (
                    raw_name,
                    decl_req or prev_req,
                    scope,
                    resolved_ver or prev_ver,
                    ver_src if resolved_ver else prev_src,
                )
            elif decl_req and prev_req and decl_req != prev_req:
                warnings.append(f"Conflicting declarations for Python package '{norm_name}' in pyproject.toml")

    project = data.get("project")
    if isinstance(project, dict):
        deps = project.get("dependencies")
        if isinstance(deps, list):
            for item in deps:
                if isinstance(item, str):
                    parsed = _parse_pep508_line(item)
                    if parsed:
                        rn, nn, dr, _ = parsed
                        rv, vs = _classify_pep508_constraint(dr)
                        _record(rn, nn, dr, SCOPE_RUNTIME, rv, vs)

        opt_deps = project.get("optional-dependencies")
        if isinstance(opt_deps, dict):
            for grp_name, grp_list in sorted(opt_deps.items()):
                if not isinstance(grp_list, list):
                    continue
                grp_low = str(grp_name).lower()
                grp_scope = SCOPE_DEV if grp_low in ("dev", "test", "tests", "lint", "typing") else SCOPE_OPTIONAL
                for item in grp_list:
                    if isinstance(item, str):
                        parsed = _parse_pep508_line(item)
                        if parsed:
                            rn, nn, dr, _ = parsed
                            rv, vs = _classify_pep508_constraint(dr)
                            _record(rn, nn, dr, grp_scope, rv, vs)

    dep_groups = data.get("dependency-groups")
    if isinstance(dep_groups, dict):
        for grp_name, grp_list in sorted(dep_groups.items()):
            if not isinstance(grp_list, list):
                continue
            grp_low = str(grp_name).lower()
            grp_scope = SCOPE_DEV if grp_low in ("dev", "test", "tests", "lint", "typing") else SCOPE_OPTIONAL
            for item in grp_list:
                if isinstance(item, str):
                    parsed = _parse_pep508_line(item)
                    if parsed:
                        rn, nn, dr, _ = parsed
                        rv, vs = _classify_pep508_constraint(dr)
                        _record(rn, nn, dr, grp_scope, rv, vs)

    build_sys = data.get("build-system")
    if isinstance(build_sys, dict) and isinstance(build_sys.get("requires"), list):
        for item in build_sys["requires"]:
            if isinstance(item, str):
                parsed = _parse_pep508_line(item)
                if parsed:
                    rn, nn, dr, _ = parsed
                    rv, vs = _classify_pep508_constraint(dr)
                    _record(rn, nn, dr, SCOPE_BUILD, rv, vs)

    tool = data.get("tool")
    poetry = tool.get("poetry") if isinstance(tool, dict) else None
    if isinstance(poetry, dict):
        def _ingest_poetry_dict(deps_obj: Any, default_scope: str) -> None:
            if not isinstance(deps_obj, dict):
                return
            for pkg_name, raw_spec in sorted(deps_obj.items()):
                if not isinstance(pkg_name, str) or not pkg_name.strip():
                    continue
                norm_name = normalize_pypi_name(pkg_name)
                if norm_name == "python":
                    continue
                scope = default_scope
                if isinstance(raw_spec, str):
                    decl_req = sanitize_requirement_string(raw_spec)
                    rv, vs = _classify_poetry_constraint(decl_req)
                elif isinstance(raw_spec, dict):
                    if raw_spec.get("optional") is True and scope == SCOPE_RUNTIME:
                        scope = SCOPE_OPTIONAL
                    if isinstance(raw_spec.get("version"), str):
                        decl_req = sanitize_requirement_string(raw_spec["version"])
                        rv, vs = _classify_poetry_constraint(decl_req)
                    elif isinstance(raw_spec.get("git"), str) or isinstance(raw_spec.get("url"), str):
                        raw_url = raw_spec.get("git") or raw_spec.get("url")
                        decl_req = sanitize_requirement_string(str(raw_url))
                        rv, vs = None, VERSION_UNAVAILABLE
                    elif isinstance(raw_spec.get("path"), str):
                        decl_req = clamp_str(f"path:{raw_spec['path']}", 255)
                        rv, vs = None, VERSION_UNAVAILABLE
                    else:
                        decl_req, rv, vs = None, None, VERSION_UNAVAILABLE
                else:
                    decl_req, rv, vs = None, None, VERSION_UNAVAILABLE
                _record(pkg_name.strip(), norm_name, decl_req, scope, rv, vs)

        _ingest_poetry_dict(poetry.get("dependencies"), SCOPE_RUNTIME)
        _ingest_poetry_dict(poetry.get("dev-dependencies"), SCOPE_DEV)
        groups = poetry.get("group")
        if isinstance(groups, dict):
            for grp_name, grp_obj in sorted(groups.items()):
                if not isinstance(grp_obj, dict):
                    continue
                grp_low = str(grp_name).lower()
                grp_scope = SCOPE_DEV if grp_low in ("dev", "test", "tests", "lint", "typing") else SCOPE_OPTIONAL
                _ingest_poetry_dict(grp_obj.get("dependencies"), grp_scope)

    return declared


def parse_python_unit(
    *,
    manifests: list[tuple[VerifiedArtifactInput, str]],
    lockfile: VerifiedArtifactInput | None,
    lockfile_text: str | None,
    max_deps: int = DEFAULT_MAX_DEPS_PER_FILE,
    max_edges: int = DEFAULT_MAX_EDGES_PER_FILE,
) -> UnitParseOutput:
    """Parse Python manifests (`requirements*.txt`, `pyproject.toml`) and optional `poetry.lock`."""
    warnings: list[str] = []
    partial_reasons: list[str] = []
    manifests_parsed = 0
    lockfiles_parsed = 0

    records_by_key: dict[str, ParsedDependencyRecord] = {}
    edges_set: set[tuple[str, str, str]] = set()

    pyproject_artifact: VerifiedArtifactInput | None = None
    pyproject_declared: dict[str, tuple[str, str | None, str, str | None, str]] = {}
    req_artifacts: list[tuple[VerifiedArtifactInput, str]] = []

    for artifact, text in sorted(manifests, key=lambda pair: pair[0].path):
        name_lower = posixpath.basename(artifact.path.lower())
        if name_lower == "pyproject.toml":
            if text.strip() == "":
                warnings.append(f"Empty manifest {artifact.path}")
                partial_reasons.append("MANIFEST_EMPTY")
                continue
            try:
                toml_data = safe_toml_loads(text, path=artifact.path)
            except DependencyParseError as exc:
                warnings.append(exc.message)
                partial_reasons.append(exc.reason_code)
                continue
            pyproject_artifact = artifact
            pyproject_declared = _collect_pyproject_declarations(toml_data, warnings)
            manifests_parsed += 1
        elif name_lower.startswith("requirements") and name_lower.endswith(".txt"):
            req_artifacts.append((artifact, text))

    # Parse standalone requirements*.txt files cleanly
    for req_artifact, req_text in req_artifacts:
        if req_text.strip() == "":
            warnings.append(f"Empty manifest {req_artifact.path}")
            partial_reasons.append("MANIFEST_EMPTY")
            continue
        manifests_parsed += 1
        parsed_reqs = _parse_requirements_txt_content(req_artifact, req_text, warnings, max_deps)
        for rn, nn, dr, scope, rv, vs in parsed_reqs:
            if len(records_by_key) >= max_deps:
                partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                break
            local_key = f"{req_artifact.path}|PyPI|{nn}|{rv or ''}|{scope}"
            if local_key in records_by_key:
                warnings.append(f"Duplicate Python requirement '{nn}' in {req_artifact.path}")
                continue
            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_PYPI,
                package_name=clamp_str(rn, 255) or nn,
                normalized_name=clamp_str(nn, 255) or nn,
                declared_requirement=dr,
                resolved_version=rv,
                version_source=vs or VERSION_UNAVAILABLE,
                dependency_depth=DEPTH_DIRECT,
                dependency_scope=scope,
                relationship_source=REL_MANIFEST_DIRECT,
                manifest_path=req_artifact.path,
                lockfile_path=None,
                manifest_file_id=req_artifact.file_id,
                lockfile_file_id=None,
            )

    # Parse poetry.lock if present & valid
    lock_data: dict[str, Any] | None = None
    if lockfile is not None and lockfile_text is not None:
        if lockfile_text.strip() == "":
            warnings.append(f"Empty lockfile {lockfile.path}")
            partial_reasons.append("LOCKFILE_EMPTY")
        else:
            try:
                lock_data = safe_toml_loads(lockfile_text, path=lockfile.path)
                lockfiles_parsed += 1
            except DependencyParseError as exc:
                warnings.append(exc.message)
                partial_reasons.append(exc.reason_code)

    if lock_data is not None and isinstance(lock_data.get("package"), list):
        pkg_key_by_norm: dict[str, str] = {}
        raw_packages = [p for p in lock_data["package"] if isinstance(p, dict)]
        prefix = lockfile.path if lockfile else "poetry.lock"

        for pkg in raw_packages:
            if len(records_by_key) >= max_deps:
                partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                break
            raw_name = pkg.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                continue
            norm_name = normalize_pypi_name(raw_name)
            raw_ver = pkg.get("version")
            resolved_ver = (
                clamp_str(str(raw_ver), 128)
                if isinstance(raw_ver, str) and raw_ver.strip()
                else None
            )
            decl_tuple = pyproject_declared.get(norm_name)

            if pyproject_artifact is not None:
                depth = DEPTH_DIRECT if decl_tuple is not None else DEPTH_TRANSITIVE
            else:
                depth = DEPTH_UNKNOWN

            if decl_tuple is not None:
                _, decl_req, scope, _, _ = decl_tuple
            else:
                decl_req = None
                groups_val = pkg.get("groups")
                cat_val = pkg.get("category")
                if isinstance(groups_val, list):
                    grp_low = {str(g).lower() for g in groups_val}
                    if "main" in grp_low:
                        scope = SCOPE_RUNTIME
                    elif grp_low & {"dev", "test", "tests", "lint", "typing"}:
                        scope = SCOPE_DEV
                    else:
                        scope = SCOPE_OPTIONAL
                elif isinstance(cat_val, str) and cat_val.strip().lower() == "dev":
                    scope = SCOPE_DEV
                elif pkg.get("optional") is True:
                    scope = SCOPE_OPTIONAL
                else:
                    scope = SCOPE_RUNTIME

            local_key = f"{prefix}|PyPI|{norm_name}|{resolved_ver or ''}|{scope}"
            pkg_key_by_norm[norm_name] = local_key
            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_PYPI,
                package_name=clamp_str(raw_name, 255) or norm_name,
                normalized_name=clamp_str(norm_name, 255) or norm_name,
                declared_requirement=decl_req,
                resolved_version=resolved_ver,
                version_source=VERSION_LOCKFILE if resolved_ver else VERSION_UNAVAILABLE,
                dependency_depth=depth,
                dependency_scope=scope,
                relationship_source=REL_LOCKFILE_GRAPH,
                manifest_path=pyproject_artifact.path if (pyproject_artifact and decl_tuple is not None) else None,
                lockfile_path=lockfile.path if lockfile else None,
                manifest_file_id=pyproject_artifact.file_id if (pyproject_artifact and decl_tuple is not None) else None,
                lockfile_file_id=lockfile.file_id if lockfile else None,
            )

        # Declared pyproject entries missing from poetry.lock
        if pyproject_artifact is not None:
            for norm_name, (rn, dr, scope, rv, vs) in sorted(pyproject_declared.items()):
                if norm_name in pkg_key_by_norm or len(records_by_key) >= max_deps:
                    continue
                local_key = f"{pyproject_artifact.path}|PyPI|{norm_name}|unres|{scope}"
                records_by_key[local_key] = ParsedDependencyRecord(
                    local_key=local_key,
                    ecosystem=ECOSYSTEM_PYPI,
                    package_name=clamp_str(rn, 255) or norm_name,
                    normalized_name=clamp_str(norm_name, 255) or norm_name,
                    declared_requirement=dr,
                    resolved_version=rv,
                    version_source=vs,
                    dependency_depth=DEPTH_DIRECT,
                    dependency_scope=scope,
                    relationship_source=REL_LOCKFILE_GRAPH,
                    manifest_path=pyproject_artifact.path,
                    lockfile_path=lockfile.path if lockfile else None,
                    manifest_file_id=pyproject_artifact.file_id,
                    lockfile_file_id=lockfile.file_id if lockfile else None,
                )

        # Parent -> child edges from poetry.lock `[package.dependencies]`
        for pkg in raw_packages:
            raw_name = pkg.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                continue
            parent_key = pkg_key_by_norm.get(normalize_pypi_name(raw_name))
            deps_map = pkg.get("dependencies")
            if not parent_key or not isinstance(deps_map, dict):
                continue
            for child_name, child_spec in sorted(deps_map.items()):
                if not isinstance(child_name, str) or len(edges_set) >= max_edges:
                    continue
                child_key = pkg_key_by_norm.get(normalize_pypi_name(child_name))
                if child_key and child_key != parent_key:
                    is_opt = isinstance(child_spec, dict) and child_spec.get("optional") is True
                    rel_type = EDGE_OPTIONAL_REQUIRES if is_opt else EDGE_REQUIRES
                    edges_set.add((parent_key, child_key, rel_type))

    elif pyproject_artifact is not None:
        if pyproject_declared:
            partial_reasons.append("DIRECT_ONLY_NO_LOCKFILE")
        for norm_name, (rn, dr, scope, rv, vs) in sorted(pyproject_declared.items()):
            if len(records_by_key) >= max_deps:
                partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                break
            local_key = f"{pyproject_artifact.path}|PyPI|{norm_name}|{rv or ''}|{scope}"
            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_PYPI,
                package_name=clamp_str(rn, 255) or norm_name,
                normalized_name=clamp_str(norm_name, 255) or norm_name,
                declared_requirement=dr,
                resolved_version=rv,
                version_source=vs,
                dependency_depth=DEPTH_DIRECT,
                dependency_scope=scope,
                relationship_source=REL_MANIFEST_DIRECT,
                manifest_path=pyproject_artifact.path,
                lockfile_path=None,
                manifest_file_id=pyproject_artifact.file_id,
                lockfile_file_id=None,
            )

    if req_artifacts and lockfile is None and "DIRECT_ONLY_NO_LOCKFILE" not in partial_reasons:
        # requirements.txt without lockfile is direct/manifest-only unless all are pinned
        pass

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
