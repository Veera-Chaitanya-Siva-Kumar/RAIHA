"""Deterministic parser for Go Modules (`go.mod` and `go.sum`)."""

from __future__ import annotations

import re

from app.github.dependencies.base import (
    DEFAULT_MAX_DEPS_PER_FILE,
    DEPTH_DIRECT,
    DEPTH_TRANSITIVE,
    DEPTH_UNKNOWN,
    ECOSYSTEM_GO,
    REL_GO_MOD_INDIRECT,
    REL_UNAVAILABLE,
    SCOPE_RUNTIME,
    VERSION_LOCKFILE,
    VERSION_PINNED_MANIFEST,
    VERSION_UNAVAILABLE,
    ParsedDependencyRecord,
    UnitParseOutput,
    VerifiedArtifactInput,
    clamp_str,
)

_GO_REQUIRE_ITEM_RE = re.compile(
    r"^\s*([^\s/]+(?:/[^\s]+)+)\s+(v[0-9]+\.[0-9]+\.[0-9]+[^\s]*)(.*)$"
)
_GO_REPLACE_RE = re.compile(
    r"^\s*([^\s/]+(?:/[^\s]+)+)(?:\s+(v[^\s]+))?\s*=>\s*(\.?[^\s]+)(?:\s+(v[^\s]+))?\s*$"
)
_GO_SUM_LINE_RE = re.compile(r"^\s*([^\s]+)\s+(v[^\s/]+)(?:/go\.mod)?\s+([^\s]+)\s*$")


def _strip_line_comment(raw_line: str) -> tuple[str, str]:
    idx = raw_line.find("//")
    if idx < 0:
        return raw_line.strip(), ""
    return raw_line[:idx].strip(), raw_line[idx + 2 :].strip()


def parse_go_unit(
    *,
    manifest: VerifiedArtifactInput | None,
    manifest_text: str | None,
    lockfile: VerifiedArtifactInput | None,
    lockfile_text: str | None,
    max_deps: int = DEFAULT_MAX_DEPS_PER_FILE,
) -> UnitParseOutput:
    """Parse go.mod and/or go.sum cleanly without fabricating parent-child edges."""
    warnings: list[str] = []
    partial_reasons: list[str] = []
    manifests_parsed = 0
    lockfiles_parsed = 0

    mod_reqs: list[tuple[str, str, bool]] = []
    replacements: dict[str, dict[str, str | None]] = {}

    if manifest is not None and manifest_text is not None:
        if manifest_text.strip() == "":
            warnings.append(f"Empty manifest {manifest.path}")
            partial_reasons.append("MANIFEST_EMPTY")
        else:
            manifests_parsed = 1
            in_require_block = False
            in_replace_block = False
            for raw_line in manifest_text.splitlines():
                code_part, comment_part = _strip_line_comment(raw_line)
                if not code_part:
                    continue
                if code_part == ")":
                    in_require_block = False
                    in_replace_block = False
                    continue

                if in_require_block:
                    m = _GO_REQUIRE_ITEM_RE.match(code_part)
                    if m:
                        mod_path, ver = m.group(1), m.group(2)
                        is_indirect = "indirect" in comment_part.lower()
                        mod_reqs.append((mod_path, ver, is_indirect))
                    continue

                if in_replace_block:
                    rm = _GO_REPLACE_RE.match(code_part)
                    if rm:
                        old_mod, old_ver, new_target, new_ver = rm.groups()
                        replacements[old_mod] = {
                            "old_version": old_ver,
                            "replacement_target": new_target,
                            "replacement_version": new_ver,
                        }
                    continue

                if code_part.startswith("require ("):
                    in_require_block = True
                    continue
                if code_part.startswith("replace ("):
                    in_replace_block = True
                    continue
                if code_part.startswith("require "):
                    m = _GO_REQUIRE_ITEM_RE.match(code_part[len("require ") :].strip())
                    if m:
                        mod_path, ver = m.group(1), m.group(2)
                        is_indirect = "indirect" in comment_part.lower()
                        mod_reqs.append((mod_path, ver, is_indirect))
                elif code_part.startswith("replace "):
                    rm = _GO_REPLACE_RE.match(code_part[len("replace ") :].strip())
                    if rm:
                        old_mod, old_ver, new_target, new_ver = rm.groups()
                        replacements[old_mod] = {
                            "old_version": old_ver,
                            "replacement_target": new_target,
                            "replacement_version": new_ver,
                        }

    sum_versions: dict[str, set[str]] = {}
    if lockfile is not None and lockfile_text is not None:
        if lockfile_text.strip() == "":
            warnings.append(f"Empty lockfile {lockfile.path}")
            partial_reasons.append("LOCKFILE_EMPTY")
        else:
            lockfiles_parsed = 1
            for raw_line in lockfile_text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue
                sm = _GO_SUM_LINE_RE.match(line)
                if sm:
                    mod_path, ver, _hash = sm.groups()
                    sum_versions.setdefault(mod_path, set()).add(ver)

    if manifests_parsed == 0 and lockfiles_parsed == 0:
        return UnitParseOutput(
            warnings=tuple(sorted(set(warnings))),
            partial_reasons=tuple(sorted(set(partial_reasons))),
        )

    records_by_key: dict[str, ParsedDependencyRecord] = {}
    seen_mod_ver_from_mod: set[tuple[str, str]] = set()
    mod_prefix = manifest.path if manifest else "go.mod"

    for mod_path, mod_ver, is_indirect in mod_reqs:
        if len(records_by_key) >= max_deps:
            partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
            break
        rep = replacements.get(mod_path)
        effective_ver: str | None = mod_ver
        ver_source = VERSION_PINNED_MANIFEST
        extra: dict[str, object] = {}

        if rep is not None and (rep["old_version"] is None or rep["old_version"] == mod_ver):
            extra["go_replace"] = rep
            rep_target = rep["replacement_target"] or ""
            rep_ver = rep["replacement_version"]
            if rep_target.startswith(("./", "../", "/")):
                # Local filesystem replacement has no registry version
                effective_ver = None
                ver_source = VERSION_UNAVAILABLE
            elif rep_ver:
                effective_ver = rep_ver
                ver_source = VERSION_PINNED_MANIFEST

        confirmed_in_sum = bool(
            effective_ver
            and (
                effective_ver in sum_versions.get(mod_path, set())
                or (rep and rep.get("replacement_target") in sum_versions and effective_ver in sum_versions.get(str(rep["replacement_target"]), set()))
            )
        )
        if confirmed_in_sum:
            ver_source = VERSION_LOCKFILE

        if effective_ver:
            seen_mod_ver_from_mod.add((mod_path, effective_ver))

        depth = DEPTH_TRANSITIVE if is_indirect else DEPTH_DIRECT
        local_key = f"{mod_prefix}|Go|{mod_path}|{effective_ver or ''}|runtime"
        if local_key in records_by_key:
            warnings.append(f"Duplicate Go requirement '{mod_path}' in {mod_prefix}")
            continue
        records_by_key[local_key] = ParsedDependencyRecord(
            local_key=local_key,
            ecosystem=ECOSYSTEM_GO,
            package_name=clamp_str(mod_path, 255) or mod_path,
            normalized_name=clamp_str(mod_path, 255) or mod_path,
            declared_requirement=clamp_str(mod_ver, 255),
            resolved_version=clamp_str(effective_ver, 128),
            version_source=ver_source,
            dependency_depth=depth,
            dependency_scope=SCOPE_RUNTIME,
            relationship_source=REL_GO_MOD_INDIRECT,
            manifest_path=manifest.path if manifest else None,
            lockfile_path=lockfile.path if (lockfile and confirmed_in_sum) else None,
            manifest_file_id=manifest.file_id if manifest else None,
            lockfile_file_id=lockfile.file_id if (lockfile and confirmed_in_sum) else None,
            extra_metadata=extra,
        )

    # Record modules present in go.sum only (never guess direct/transitive or parent edges)
    if lockfile is not None and lockfiles_parsed == 1:
        sum_prefix = lockfile.path
        for mod_path in sorted(sum_versions.keys()):
            for ver in sorted(sum_versions[mod_path]):
                if (mod_path, ver) in seen_mod_ver_from_mod:
                    continue
                if len(records_by_key) >= max_deps:
                    partial_reasons.append("DEPENDENCY_COUNT_LIMIT_REACHED")
                    break
                local_key = f"{sum_prefix}|Go|{mod_path}|{ver}|unknown"
                records_by_key[local_key] = ParsedDependencyRecord(
                    local_key=local_key,
                    ecosystem=ECOSYSTEM_GO,
                    package_name=clamp_str(mod_path, 255) or mod_path,
                    normalized_name=clamp_str(mod_path, 255) or mod_path,
                    declared_requirement=None,
                    resolved_version=clamp_str(ver, 128),
                    version_source=VERSION_LOCKFILE,
                    dependency_depth=DEPTH_UNKNOWN,
                    dependency_scope="unknown",
                    relationship_source=REL_UNAVAILABLE,
                    manifest_path=None,
                    lockfile_path=lockfile.path,
                    manifest_file_id=None,
                    lockfile_file_id=lockfile.file_id,
                    extra_metadata={"go_sum_only": True},
                )

    return UnitParseOutput(
        dependencies=tuple(sorted(records_by_key.values(), key=lambda r: r.dependency_key)),
        edges=(),  # go.sum does not contain parent-child relationships
        manifests_parsed=manifests_parsed,
        lockfiles_parsed=lockfiles_parsed,
        warnings=tuple(sorted(set(warnings))),
        partial_reasons=tuple(sorted(set(partial_reasons))),
    )
