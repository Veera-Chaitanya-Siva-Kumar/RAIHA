"""Common Stage 3B dependency parser contracts, security guards, and normalization helpers."""

from __future__ import annotations

import hashlib
import json
import posixpath
import re
import tomllib
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.services.storage_service import StorageBackend, StorageError

DEPENDENCY_ANALYZER_VERSION = "3b.1.0"

# Canonical ecosystems (aligned with OSV ecosystem naming)
ECOSYSTEM_NPM = "npm"
ECOSYSTEM_PYPI = "PyPI"
ECOSYSTEM_CARGO = "crates.io"
ECOSYSTEM_COMPOSER = "Packagist"
ECOSYSTEM_GO = "Go"
ECOSYSTEM_MAVEN = "Maven"
ECOSYSTEM_NUGET = "NuGet"

# Depth & provenance enums matching Stage 3A GitHubRepositoryDependency schema
DEPTH_DIRECT = "direct"
DEPTH_TRANSITIVE = "transitive"
DEPTH_UNKNOWN = "unknown"

SCOPE_RUNTIME = "runtime"
SCOPE_DEV = "dev"
SCOPE_BUILD = "build"
SCOPE_OPTIONAL = "optional"
SCOPE_TEST = "test"
SCOPE_UNKNOWN = "unknown"

VERSION_LOCKFILE = "lockfile"
VERSION_PINNED_MANIFEST = "pinned_manifest"
VERSION_MANIFEST_RANGE_ONLY = "manifest_range_only"
VERSION_UNRESOLVED_VARIABLE = "unresolved_variable"
VERSION_UNAVAILABLE = "unavailable"

REL_LOCKFILE_GRAPH = "lockfile_graph"
REL_GO_MOD_INDIRECT = "go_mod_indirect_marker"
REL_MANIFEST_DIRECT = "manifest_only_direct"
REL_UNAVAILABLE = "unavailable"

EDGE_REQUIRES = "requires"
EDGE_DEV_REQUIRES = "dev_requires"
EDGE_BUILD_REQUIRES = "build_requires"
EDGE_OPTIONAL_REQUIRES = "optional_requires"

# Strict resource caps
DEFAULT_MAX_MANIFEST_BYTES = 262_144
DEFAULT_MAX_LOCKFILE_BYTES = 1_048_576
DEFAULT_MAX_JSON_DEPTH = 48
DEFAULT_MAX_XML_DEPTH = 32
DEFAULT_MAX_XML_ELEMENTS = 25_000
DEFAULT_MAX_DEPS_PER_FILE = 3_000
DEFAULT_MAX_EDGES_PER_FILE = 12_000
DEFAULT_MAX_TOTAL_DEPS = 10_000
DEFAULT_MAX_TOTAL_EDGES = 30_000

_XML_UNSAFE_DECL_RE = re.compile(r"<!\s*(?:doctype|entity)\b", re.IGNORECASE)
_URL_CREDENTIALS_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)([^/\s@]+)@")
_EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()


class DependencyParseError(Exception):
    """Typed non-fatal per-file dependency parser failure."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.message = message


@dataclass(frozen=True, slots=True)
class VerifiedArtifactInput:
    """Snapshot-bound sanitized manifest or lockfile descriptor."""

    path: str
    file_id: uuid.UUID | None = None
    retrieval_status: str = "retrieved"
    redaction_status: str = "clean"
    sanitized_storage_key: str | None = None
    sanitized_sha256: str | None = None
    sanitized_size_bytes: int | None = None
    raw_bytes: bytes | None = None


@dataclass(frozen=True, slots=True)
class ParsedDependencyRecord:
    """Normalized ecosystem dependency compatible with GitHubRepositoryDependency."""

    local_key: str
    ecosystem: str
    package_name: str
    normalized_name: str
    declared_requirement: str | None
    resolved_version: str | None
    version_source: str
    dependency_depth: str
    dependency_scope: str
    relationship_source: str
    manifest_path: str | None = None
    lockfile_path: str | None = None
    manifest_file_id: uuid.UUID | None = None
    lockfile_file_id: uuid.UUID | None = None
    dependency_key: str = ""
    extra_metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.dependency_key:
            object.__setattr__(
                self,
                "dependency_key",
                make_dependency_key(self.local_key),
            )


@dataclass(frozen=True, slots=True)
class ParsedDependencyEdge:
    """Directed parent -> child dependency edge within a parsed repository unit."""

    parent_key: str
    child_key: str
    relationship_type: str = EDGE_REQUIRES


@dataclass(frozen=True, slots=True)
class UnitParseOutput:
    """Normalized output of a single ecosystem parser unit."""

    dependencies: tuple[ParsedDependencyRecord, ...] = ()
    edges: tuple[ParsedDependencyEdge, ...] = ()
    manifests_parsed: int = 0
    lockfiles_parsed: int = 0
    warnings: tuple[str, ...] = ()
    partial_reasons: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DependencyParseResult:
    """Aggregate deterministic parser output for an entire repository snapshot."""

    analyzer_version: str
    dependencies: tuple[ParsedDependencyRecord, ...]
    edges: tuple[ParsedDependencyEdge, ...]
    manifests_discovered: int
    manifests_parsed: int
    lockfiles_discovered: int
    lockfiles_parsed: int
    ecosystems_detected: tuple[str, ...]
    has_lockfile_coverage: bool
    warnings: tuple[str, ...]
    partial_reasons: tuple[str, ...]


def make_dependency_key(raw_key: str) -> str:
    """Produce a deterministic DB-safe dependency_key guaranteed <= 512 chars."""
    cleaned = raw_key.strip()
    if len(cleaned) <= 512:
        return cleaned
    digest = hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:32]
    prefix = cleaned[: 512 - 33]
    return f"{prefix}:{digest}"


def clamp_str(value: str | None, max_len: int) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) <= max_len:
        return stripped
    return stripped[:max_len]


def sanitize_requirement_string(raw_value: str | None) -> str | None:
    """Strip embedded URL credentials from declared requirement strings cleanly."""
    if raw_value is None:
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    # Strip userinfo from embedded HTTP/HTTPS/SSH/Git URLs before storing
    def _strip_url_creds(match: re.Match[str]) -> str:
        scheme = match.group(1)
        return f"{scheme}[REDACTED_CREDENTIALS]@"

    sanitized = _URL_CREDENTIALS_RE.sub(_strip_url_creds, cleaned)
    return clamp_str(sanitized, 255)


def redact_url_userinfo(url_str: str) -> str:
    """Remove any userinfo component from an arbitrary URL string."""
    try:
        parsed = urlsplit(url_str.strip())
        if parsed.username or parsed.password:
            host = parsed.hostname or ""
            netloc = f"{host}:{parsed.port}" if parsed.port else host
            return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))
    except ValueError:
        pass
    return _URL_CREDENTIALS_RE.sub(r"\1", url_str)


def read_verified_artifact_bytes(
    artifact: VerifiedArtifactInput,
    *,
    storage: StorageBackend | None = None,
    max_bytes: int,
) -> bytes | None:
    """Read verified sanitized bytes strictly; fail closed on unverified or missing files."""
    if artifact.retrieval_status != "retrieved" or artifact.redaction_status not in ("clean", "redacted"):
        return None

    if artifact.raw_bytes is not None:
        if len(artifact.raw_bytes) > max_bytes:
            raise DependencyParseError(
                "DEPENDENCY_FILE_OVERSIZE",
                f"Artifact {artifact.path} exceeds max allowed byte limit ({max_bytes}).",
            )
        if artifact.sanitized_sha256 is not None:
            actual_sha = hashlib.sha256(artifact.raw_bytes).hexdigest()
            if actual_sha != artifact.sanitized_sha256:
                raise DependencyParseError(
                    "DEPENDENCY_SHA256_MISMATCH",
                    f"Artifact {artifact.path} failed SHA-256 verification.",
                )
        return artifact.raw_bytes

    is_empty = (
        artifact.sanitized_storage_key is None
        and artifact.sanitized_size_bytes == 0
        and artifact.sanitized_sha256 in (None, _EMPTY_SHA256)
    )
    if is_empty:
        return b""

    if artifact.sanitized_size_bytes is not None and artifact.sanitized_size_bytes > max_bytes:
        raise DependencyParseError(
            "DEPENDENCY_FILE_OVERSIZE",
            f"Artifact {artifact.path} exceeds max allowed byte limit ({max_bytes}).",
        )

    if storage is None or not artifact.sanitized_storage_key or not artifact.sanitized_sha256:
        raise DependencyParseError(
            "MISSING_OR_CORRUPT_DEPENDENCY_FILE",
            f"Verified sanitized storage is unavailable for {artifact.path}.",
        )

    if not storage.verify_sha256(artifact.sanitized_storage_key, artifact.sanitized_sha256):
        raise DependencyParseError(
            "MISSING_OR_CORRUPT_DEPENDENCY_FILE",
            f"Sanitized SHA-256 verification failed for {artifact.path}.",
        )

    try:
        raw = storage.read_bytes_bounded(artifact.sanitized_storage_key, max_bytes)
    except StorageError as exc:
        raise DependencyParseError(
            "MISSING_OR_CORRUPT_DEPENDENCY_FILE",
            f"Failed bounded storage read for {artifact.path}.",
        ) from exc

    if len(raw) > max_bytes:
        raise DependencyParseError(
            "DEPENDENCY_FILE_OVERSIZE",
            f"Artifact {artifact.path} exceeds max allowed byte limit ({max_bytes}).",
        )
    return raw


def decode_strict_utf8(raw_bytes: bytes, *, max_bytes: int, path: str) -> str:
    """Strictly decode UTF-8 / UTF-8-BOM text after enforcing byte bounds."""
    if len(raw_bytes) > max_bytes:
        raise DependencyParseError(
            "DEPENDENCY_FILE_OVERSIZE",
            f"{path} exceeds max parse limit ({max_bytes} bytes).",
        )
    if b"\x00" in raw_bytes[:8192]:
        raise DependencyParseError(
            "DEPENDENCY_MALFORMED_FILE",
            f"{path} contains unexpected binary NUL bytes.",
        )
    payload = raw_bytes[3:] if raw_bytes.startswith(b"\xef\xbb\xbf") else raw_bytes
    try:
        return payload.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise DependencyParseError(
            "DEPENDENCY_UNSUPPORTED_ENCODING",
            f"{path} is not valid UTF-8.",
        ) from exc


def _check_json_nesting(text: str, *, max_depth: int) -> None:
    """Linear O(n) bracket-nesting scan preventing deep recursion before json.loads."""
    depth = 0
    in_string = False
    escape = False
    for ch in text:
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch in "{[":
            depth += 1
            if depth > max_depth:
                raise DependencyParseError(
                    "DEPENDENCY_JSON_TOO_DEEP",
                    f"JSON nesting exceeded maximum depth of {max_depth}.",
                )
        elif ch in "}]":
            if depth > 0:
                depth -= 1


def safe_json_loads(
    text: str,
    *,
    path: str,
    max_depth: int = DEFAULT_MAX_JSON_DEPTH,
) -> dict[str, Any]:
    """Safely parse a JSON object with explicit nesting-depth and type validation."""
    _check_json_nesting(text, max_depth=max_depth)
    try:
        parsed = json.loads(text)
    except (json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise DependencyParseError(
            "DEPENDENCY_MALFORMED_JSON",
            f"Malformed JSON in {path}.",
        ) from exc
    if not isinstance(parsed, dict):
        raise DependencyParseError(
            "DEPENDENCY_MALFORMED_JSON",
            f"Expected JSON object at root of {path}.",
        )
    return parsed


def safe_toml_loads(text: str, *, path: str) -> dict[str, Any]:
    """Safely parse a TOML file using stdlib tomllib."""
    try:
        parsed = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError, ValueError) as exc:
        raise DependencyParseError(
            "DEPENDENCY_MALFORMED_TOML",
            f"Malformed TOML in {path}.",
        ) from exc
    if not isinstance(parsed, dict):
        raise DependencyParseError(
            "DEPENDENCY_MALFORMED_TOML",
            f"Expected TOML table at root of {path}.",
        )
    return parsed


def safe_xml_fromstring(
    text: str,
    *,
    path: str,
    max_depth: int = DEFAULT_MAX_XML_DEPTH,
    max_elements: int = DEFAULT_MAX_XML_ELEMENTS,
) -> ET.Element:
    """Strictly reject DOCTYPE/ENTITY declarations and bound XML depth/element counts."""
    if _XML_UNSAFE_DECL_RE.search(text):
        raise DependencyParseError(
            "UNSAFE_XML_DECLARATION",
            f"Rejected unsafe DOCTYPE/ENTITY declaration in {path}.",
        )
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, ValueError, RecursionError) as exc:
        raise DependencyParseError(
            "DEPENDENCY_MALFORMED_XML",
            f"Malformed XML in {path}.",
        ) from exc

    # Iterative depth and element-count verification
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    seen = 0
    while stack:
        node, depth = stack.pop()
        seen += 1
        if seen > max_elements:
            raise DependencyParseError(
                "DEPENDENCY_XML_TOO_LARGE",
                f"XML element count exceeded limit ({max_elements}) in {path}.",
            )
        if depth > max_depth:
            raise DependencyParseError(
                "DEPENDENCY_XML_TOO_DEEP",
                f"XML nesting exceeded maximum depth ({max_depth}) in {path}.",
            )
        for child in node:
            stack.append((child, depth + 1))
    return root


def xml_local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1]
    return tag


def get_dir_prefix(path: str) -> str:
    idx = path.rfind("/")
    return path[:idx] if idx >= 0 else ""


def get_basename_lower(path: str) -> str:
    return posixpath.basename(path.lower())
