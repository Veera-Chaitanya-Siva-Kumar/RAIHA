"""Deterministic non-executing parser for Java/JVM (`pom.xml`, `build.gradle*`, `gradle.lockfile`)."""

from __future__ import annotations

import posixpath
import re

from app.github.dependencies.base import (
    DEFAULT_MAX_DEPS_PER_FILE,
    DEPTH_DIRECT,
    DEPTH_UNKNOWN,
    ECOSYSTEM_MAVEN,
    REL_LOCKFILE_GRAPH,
    REL_MANIFEST_DIRECT,
    REL_UNAVAILABLE,
    SCOPE_BUILD,
    SCOPE_OPTIONAL,
    SCOPE_RUNTIME,
    SCOPE_TEST,
    VERSION_LOCKFILE,
    VERSION_MANIFEST_RANGE_ONLY,
    VERSION_PINNED_MANIFEST,
    VERSION_UNAVAILABLE,
    VERSION_UNRESOLVED_VARIABLE,
    DependencyParseError,
    ParsedDependencyRecord,
    UnitParseOutput,
    VerifiedArtifactInput,
    clamp_str,
    safe_xml_fromstring,
    sanitize_requirement_string,
    xml_local_name,
)

# Bounded linear patterns for static Gradle dependency literals (zero code execution)
_GRADLE_SHORT_RE = re.compile(
    r"""^\s*(implementation|api|compileOnly|runtimeOnly|testImplementation|testRuntimeOnly|testCompileOnly|annotationProcessor|kapt)\s*(?:\(\s*|\s+)['"]([A-Za-z0-9_.-]+):([A-Za-z0-9_.-]+)(?::([^'"]+))?['"]\s*\)?"""
)
_GRADLE_DYNAMIC_CALL_RE = re.compile(
    r"""^\s*(implementation|api|compileOnly|runtimeOnly|testImplementation|testRuntimeOnly|testCompileOnly|annotationProcessor|kapt)\s*\(([^)]{1,240})\)"""
)
_GRADLE_GROUP_NAME_VER_RE = re.compile(
    r"""group\s*[:=]\s*['"]([A-Za-z0-9_.-]+)['"]\s*,\s*name\s*[:=]\s*['"]([A-Za-z0-9_.-]+)['"](?:\s*,\s*version\s*[:=]\s*['"]([^'"]+)['"])?"""
)
_GRADLE_LOCK_LINE_RE = re.compile(r"^([A-Za-z0-9_.-]+):([A-Za-z0-9_.-]+):([^=\s]+)=(.*)$")
_MAVEN_RANGE_RE = re.compile(r"[\[\]\(\),]|\+$")


def normalize_maven_coordinate(group_id: str, artifact_id: str) -> str:
    return f"{group_id.strip()}:{artifact_id.strip()}"


def classify_jvm_version(raw_ver: str | None) -> tuple[str | None, str]:
    """Classify Maven/Gradle declared version strictly without resolving variables or BOMs."""
    if raw_ver is None or not raw_ver.strip():
        return None, VERSION_UNAVAILABLE
    cleaned = raw_ver.strip()
    if "$" in cleaned or "@" in cleaned:
        return None, VERSION_UNRESOLVED_VARIABLE
    low = cleaned.lower()
    if low in ("latest.release", "latest.integration", "latest", "release"):
        return None, VERSION_MANIFEST_RANGE_ONLY
    if _MAVEN_RANGE_RE.search(cleaned):
        return None, VERSION_MANIFEST_RANGE_ONLY
    return clamp_str(cleaned, 128), VERSION_PINNED_MANIFEST


def _map_maven_scope(scope_str: str | None, is_optional: bool) -> str:
    if is_optional:
        return SCOPE_OPTIONAL
    low = (scope_str or "").strip().lower()
    if low == "test":
        return SCOPE_TEST
    return SCOPE_RUNTIME


def _map_gradle_configuration(config_str: str) -> str:
    low = config_str.strip().lower()
    if "test" in low:
        return SCOPE_TEST
    if "annotationprocessor" in low or "kapt" in low:
        return SCOPE_BUILD
    return SCOPE_RUNTIME


def parse_jvm_unit(
    *,
    manifests: list[tuple[VerifiedArtifactInput, str]],
    lockfile: VerifiedArtifactInput | None,
    lockfile_text: str | None,
    max_deps: int = DEFAULT_MAX_DEPS_PER_FILE,
) -> UnitParseOutput:
    """Parse pom.xml, build.gradle(.kts), and/or gradle.lockfile safely and deterministically."""
    warnings: list[str] = []
    partial_reasons: list[str] = []
    manifests_parsed = 0
    lockfiles_parsed = 0

    declared_entries: list[
        tuple[VerifiedArtifactInput, str, str | None, str, str | None, str, dict[str, str]]
    ] = []

    for artifact, text in sorted(manifests, key=lambda pair: pair[0].path):
        name_lower = posixpath.basename(artifact.path.lower())
        if text.strip() == "":
            warnings.append(f"Empty manifest {artifact.path}")
            partial_reasons.append("MANIFEST_EMPTY")
            continue

        if name_lower == "pom.xml":
            try:
                root = safe_xml_fromstring(text, path=artifact.path)
            except DependencyParseError as exc:
                warnings.append(exc.message)
                partial_reasons.append(exc.reason_code)
                continue
            manifests_parsed += 1
            for child in root:
                if xml_local_name(child.tag) != "dependencies":
                    continue
                for dep_el in child:
                    if xml_local_name(dep_el.tag) != "dependency":
                        continue
                    fields: dict[str, str] = {}
                    for leaf in dep_el:
                        if leaf.text and leaf.text.strip():
                            fields[xml_local_name(leaf.tag)] = leaf.text.strip()
                    group_id = fields.get("groupId")
                    artifact_id = fields.get("artifactId")
                    if not group_id or not artifact_id:
                        continue
                    # Unresolved coordinate variables (rare, e.g., ${project.groupId}) keep raw name honestly
                    coord = normalize_maven_coordinate(group_id, artifact_id)
                    raw_ver = fields.get("version")
                    decl_req = sanitize_requirement_string(raw_ver) if raw_ver else None
                    rv, vs = classify_jvm_version(raw_ver)
                    is_opt = fields.get("optional", "").lower() == "true"
                    scope = _map_maven_scope(fields.get("scope"), is_opt)
                    extra: dict[str, str] = {}
                    if fields.get("scope"):
                        extra["maven_scope"] = fields["scope"]
                    declared_entries.append((artifact, coord, decl_req, scope, rv, vs, extra))

        elif name_lower in ("build.gradle", "build.gradle.kts"):
            manifests_parsed += 1
            for raw_line in text.splitlines():
                stripped = raw_line.split("//", 1)[0].strip()
                if not stripped:
                    continue
                sm = _GRADLE_SHORT_RE.match(stripped)
                if sm:
                    cfg, grp, art, ver = sm.groups()
                    coord = normalize_maven_coordinate(grp, art)
                    decl_req = sanitize_requirement_string(ver) if ver else None
                    rv, vs = classify_jvm_version(ver)
                    scope = _map_gradle_configuration(cfg)
                    declared_entries.append(
                        (artifact, coord, decl_req, scope, rv, vs, {"gradle_configuration": cfg})
                    )
                    continue
                gm = _GRADLE_GROUP_NAME_VER_RE.search(stripped)
                cm = _GRADLE_DYNAMIC_CALL_RE.match(stripped)
                if gm and cm:
                    cfg = cm.group(1)
                    grp, art, ver = gm.groups()
                    coord = normalize_maven_coordinate(grp, art)
                    decl_req = sanitize_requirement_string(ver) if ver else None
                    rv, vs = classify_jvm_version(ver)
                    scope = _map_gradle_configuration(cfg)
                    declared_entries.append(
                        (artifact, coord, decl_req, scope, rv, vs, {"gradle_configuration": cfg})
                    )
                elif cm and ("$" in cm.group(2) or "libs." in cm.group(2)):
                    warnings.append(
                        f"Skipped dynamic or catalog dependency expression in {artifact.path}: {cm.group(1)}(...)"
                    )

    lock_entries: dict[tuple[str, str], str] = {}
    if lockfile is not None and lockfile_text is not None:
        if lockfile_text.strip() == "":
            warnings.append(f"Empty lockfile {lockfile.path}")
            partial_reasons.append("LOCKFILE_EMPTY")
        else:
            lockfiles_parsed = 1
            for raw_line in lockfile_text.splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or line.startswith("empty="):
                    continue
                lm = _GRADLE_LOCK_LINE_RE.match(line)
                if lm:
                    grp, art, ver, cfgs = lm.groups()
                    coord = normalize_maven_coordinate(grp, art)
                    lock_entries[(coord, ver)] = cfgs

    if manifests_parsed == 0 and lockfiles_parsed == 0:
        return UnitParseOutput(
            warnings=tuple(sorted(set(warnings))),
            partial_reasons=tuple(sorted(set(partial_reasons))),
        )

    records_by_key: dict[str, ParsedDependencyRecord] = {}
    matched_lock_coords: set[tuple[str, str]] = set()
    lock_versions_by_coord: dict[str, list[str]] = {}
    for coord, ver in sorted(lock_entries.keys()):
        lock_versions_by_coord.setdefault(coord, []).append(ver)

    for artifact, coord, decl_req, scope, rv, vs, extra in declared_entries:
        if len(records_by_key) >= max_deps:
            partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
            break
        resolved_ver = rv
        ver_source = vs
        used_lockfile: VerifiedArtifactInput | None = None

        lock_vers = lock_versions_by_coord.get(coord, [])
        if lockfile is not None and len(lock_vers) == 1:
            resolved_ver = clamp_str(lock_vers[0], 128)
            ver_source = VERSION_LOCKFILE
            used_lockfile = lockfile
            matched_lock_coords.add((coord, lock_vers[0]))

        local_key = f"{artifact.path}|Maven|{coord}|{resolved_ver or ''}|{scope}"
        if local_key in records_by_key:
            warnings.append(f"Duplicate Maven/Gradle dependency '{coord}' in {artifact.path}")
            continue
        records_by_key[local_key] = ParsedDependencyRecord(
            local_key=local_key,
            ecosystem=ECOSYSTEM_MAVEN,
            package_name=clamp_str(coord, 255) or coord,
            normalized_name=clamp_str(coord, 255) or coord,
            declared_requirement=decl_req,
            resolved_version=resolved_ver,
            version_source=ver_source,
            dependency_depth=DEPTH_DIRECT,
            dependency_scope=scope,
            relationship_source=REL_MANIFEST_DIRECT,
            manifest_path=artifact.path,
            lockfile_path=used_lockfile.path if used_lockfile else None,
            manifest_file_id=artifact.file_id,
            lockfile_file_id=used_lockfile.file_id if used_lockfile else None,
            extra_metadata=extra,
        )

    if lockfile is not None and lockfiles_parsed == 1:
        for (coord, ver), cfgs in sorted(lock_entries.items()):
            if (coord, ver) in matched_lock_coords:
                continue
            if len(records_by_key) >= max_deps:
                partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                break
            scope = _map_gradle_configuration(cfgs)
            local_key = f"{lockfile.path}|Maven|{coord}|{ver}|{scope}"
            records_by_key[local_key] = ParsedDependencyRecord(
                local_key=local_key,
                ecosystem=ECOSYSTEM_MAVEN,
                package_name=clamp_str(coord, 255) or coord,
                normalized_name=clamp_str(coord, 255) or coord,
                declared_requirement=None,
                resolved_version=clamp_str(ver, 128),
                version_source=VERSION_LOCKFILE,
                dependency_depth=DEPTH_UNKNOWN,
                dependency_scope=scope,
                relationship_source=REL_UNAVAILABLE,
                manifest_path=None,
                lockfile_path=lockfile.path,
                manifest_file_id=None,
                lockfile_file_id=lockfile.file_id,
                extra_metadata={"gradle_configurations": cfgs},
            )
    elif declared_entries:
        partial_reasons.append("DIRECT_ONLY_NO_LOCKFILE")

    return UnitParseOutput(
        dependencies=tuple(sorted(records_by_key.values(), key=lambda r: r.dependency_key)),
        edges=(),
        manifests_parsed=manifests_parsed,
        lockfiles_parsed=lockfiles_parsed,
        warnings=tuple(sorted(set(warnings))),
        partial_reasons=tuple(sorted(set(partial_reasons))),
    )
