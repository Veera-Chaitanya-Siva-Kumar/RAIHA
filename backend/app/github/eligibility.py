"""Stage 2B file eligibility rules, raw Git path validation, and strict UTF-8 decoder."""

from __future__ import annotations

import mimetypes
import posixpath
from dataclasses import dataclass

from app.github.client import GitHubTreeEntry

DEFAULT_EXCLUDED_DIR_NAMES = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
        "out",
        ".next",
        ".nuxt",
        "coverage",
        ".nyc_output",
        "target",
        "vendor",
        ".gradle",
    }
)

SUPPORTED_LOCKFILE_NAMES = frozenset(
    {
        "package-lock.json",
        "poetry.lock",
        "uv.lock",
        "pipfile.lock",
        "cargo.lock",
        "composer.lock",
        "go.sum",
        "gradle.lockfile",
        "packages.lock.json",
    }
)

_UNSUPPORTED_LOCKFILE_NAMES = frozenset(
    {
        "pnpm-lock.yaml",
        "yarn.lock",
        "gemfile.lock",
        "shrinkwrap.yaml",
        "flake.lock",
    }
)

_LOCKFILE_NAMES = SUPPORTED_LOCKFILE_NAMES | _UNSUPPORTED_LOCKFILE_NAMES

_BINARY_EXTENSIONS = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".bmp",
        ".tiff",
        ".tif",
        ".avif",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".otf",
        ".mp3",
        ".mp4",
        ".wav",
        ".avi",
        ".mov",
        ".webm",
        ".pdf",
        ".doc",
        ".docx",
        ".xls",
        ".xlsx",
        ".ppt",
        ".pptx",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        ".jar",
        ".war",
        ".ear",
        ".pyc",
        ".pyo",
        ".pyd",
        ".so",
        ".dll",
        ".exe",
        ".bin",
        ".wasm",
        ".class",
        ".o",
        ".a",
        ".lib",
        ".sqlite",
        ".db",
        ".parquet",
        ".pickle",
        ".pkl",
    }
)

_EXPLICIT_MIME_MAP: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".bmp": "image/bmp",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".ppt": "application/vnd.ms-powerpoint",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".zip": "application/zip",
    ".wasm": "application/wasm",
}


def mime_content_type_for_path(path: str) -> str:
    """Return a deterministic MIME content type for binary/asset metadata."""
    _, ext = posixpath.splitext(path.lower())
    if ext in _EXPLICIT_MIME_MAP:
        return _EXPLICIT_MIME_MAP[ext]
    guessed, _ = mimetypes.guess_type(path)
    return guessed or "application/octet-stream"

_SENSITIVE_FILENAMES = frozenset(
    {
        ".env",
        ".npmrc",
        ".pypirc",
        ".netrc",
        ".htpasswd",
        ".pgpass",
        "id_rsa",
        "id_dsa",
        "id_ecdsa",
        "id_ed25519",
        "credentials.json",
        "service-account.json",
        "serviceaccountkey.json",
    }
)

_SENSITIVE_EXTENSIONS = frozenset(
    {".pem", ".key", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".ovpn", ".der"}
)

_SAFE_ENV_TEMPLATE_SUFFIXES = (".example", ".sample", ".template", ".dist")

_MANIFEST_PRIORITY_NAMES = frozenset(
    {
        "package.json",
        "requirements.txt",
        "pyproject.toml",
        "pipfile",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        "cargo.toml",
        "go.mod",
        "composer.json",
        "gemfile",
        "dockerfile",
        "docker-compose.yml",
        "docker-compose.yaml",
    }
)


@dataclass(frozen=True)
class EligibilityDecision:
    eligible: bool
    normalized_path: str | None
    priority_tier: int
    is_binary: bool = False
    is_symlink: bool = False
    is_submodule: bool = False
    is_lockfile: bool = False
    max_bytes: int | None = None
    skip_reason: str | None = None
    redaction_status: str = "not_applicable"


@dataclass(frozen=True)
class DecodedSourceResult:
    ok: bool
    text: str | None = None
    encoding: str | None = None
    is_binary: bool = False
    skip_reason: str | None = None


def validate_raw_git_path(raw_path: str) -> str | None:
    """Validate raw Git tree path strictly before any path normalization."""
    if not raw_path or len(raw_path) > 1024:
        return None
    if "\x00" in raw_path or "\\" in raw_path:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):
        return None
    if raw_path.startswith("/") or raw_path.endswith("/"):
        return None
    segments = raw_path.split("/")
    for seg in segments:
        if seg in ("", ".", ".."):
            return None
    return raw_path


def _is_sensitive_filename(filename_lower: str) -> bool:
    if filename_lower in _SENSITIVE_FILENAMES:
        return True
    if filename_lower.startswith(".env."):
        if any(filename_lower.endswith(sfx) for sfx in _SAFE_ENV_TEMPLATE_SUFFIXES):
            return False
        return True
    _, ext = posixpath.splitext(filename_lower)
    if ext in _SENSITIVE_EXTENSIONS:
        return True
    if filename_lower.startswith(("id_rsa.", "id_ed25519.", "id_ecdsa.", "id_dsa.")):
        return True
    return False


def evaluate_pre_fetch_eligibility(
    entry: GitHubTreeEntry,
    *,
    max_file_bytes: int,
    retrieve_lockfiles: bool = True,
    max_lockfile_bytes: int | None = None,
    retrieve_binary_assets: bool = True,
    max_binary_bytes: int | None = None,
) -> EligibilityDecision:
    """Apply Stage 2B security and eligibility rules prior to retrieving blob bytes."""
    validated_path = validate_raw_git_path(entry.path)
    if validated_path is None:
        return EligibilityDecision(
            eligible=False,
            normalized_path=None,
            priority_tier=99,
            skip_reason="invalid_path",
        )

    if entry.mode == "120000":
        return EligibilityDecision(
            eligible=False,
            normalized_path=validated_path,
            priority_tier=99,
            is_symlink=True,
            skip_reason="symlink",
        )

    if entry.mode == "160000" or entry.entry_type == "commit":
        return EligibilityDecision(
            eligible=False,
            normalized_path=validated_path,
            priority_tier=99,
            is_submodule=True,
            skip_reason="submodule",
        )

    if entry.entry_type != "blob":
        return EligibilityDecision(
            eligible=False,
            normalized_path=validated_path,
            priority_tier=99,
            skip_reason="unsupported_entry_type",
        )

    parts = validated_path.split("/")
    if any(part in DEFAULT_EXCLUDED_DIR_NAMES for part in parts[:-1]):
        return EligibilityDecision(
            eligible=False,
            normalized_path=validated_path,
            priority_tier=99,
            skip_reason="excluded_dir",
        )

    filename_lower = parts[-1].lower()
    if _is_sensitive_filename(filename_lower):
        return EligibilityDecision(
            eligible=False,
            normalized_path=validated_path,
            priority_tier=99,
            skip_reason="sensitive_file_policy",
            redaction_status="blocked",
        )

    if filename_lower in SUPPORTED_LOCKFILE_NAMES:
        if not retrieve_lockfiles:
            return EligibilityDecision(
                eligible=False,
                normalized_path=validated_path,
                priority_tier=99,
                is_lockfile=True,
                skip_reason="lock_file",
            )
        effective_limit = max_lockfile_bytes if max_lockfile_bytes is not None else max_file_bytes
        if entry.size is not None and entry.size > effective_limit:
            return EligibilityDecision(
                eligible=False,
                normalized_path=validated_path,
                priority_tier=99,
                is_lockfile=True,
                skip_reason="oversize",
            )
        return EligibilityDecision(
            eligible=True,
            normalized_path=validated_path,
            priority_tier=0,
            is_lockfile=True,
            max_bytes=effective_limit,
        )

    if filename_lower in _UNSUPPORTED_LOCKFILE_NAMES:
        return EligibilityDecision(
            eligible=False,
            normalized_path=validated_path,
            priority_tier=99,
            is_lockfile=True,
            skip_reason="lock_file",
        )

    _, ext = posixpath.splitext(filename_lower)
    if ext in _BINARY_EXTENSIONS:
        if not retrieve_binary_assets:
            return EligibilityDecision(
                eligible=False,
                normalized_path=validated_path,
                priority_tier=99,
                is_binary=True,
                skip_reason="binary_file",
            )
        effective_binary_limit = (
            max_binary_bytes if max_binary_bytes is not None else max_file_bytes
        )
        if entry.size is not None and entry.size > effective_binary_limit:
            return EligibilityDecision(
                eligible=False,
                normalized_path=validated_path,
                priority_tier=99,
                is_binary=True,
                skip_reason="oversize",
            )
        return EligibilityDecision(
            eligible=True,
            normalized_path=validated_path,
            priority_tier=2,
            is_binary=True,
            max_bytes=effective_binary_limit,
        )

    if filename_lower.endswith((".min.js", ".min.css", ".bundle.js", ".bundle.css", ".map")):
        return EligibilityDecision(
            eligible=False,
            normalized_path=validated_path,
            priority_tier=99,
            skip_reason="minified_or_generated",
        )

    if entry.size is not None and entry.size > max_file_bytes:
        return EligibilityDecision(
            eligible=False,
            normalized_path=validated_path,
            priority_tier=99,
            skip_reason="oversize",
        )

    priority = (
        0
        if (
            filename_lower in _MANIFEST_PRIORITY_NAMES
            or filename_lower.startswith("requirements")
            or ext == ".csproj"
        )
        else 1
    )
    return EligibilityDecision(
        eligible=True,
        normalized_path=validated_path,
        priority_tier=priority,
    )


def strict_decode_text_bytes(raw_bytes: bytes) -> DecodedSourceResult:
    """Strictly decode supported Unicode text (UTF-8, UTF-8-BOM, UTF-16/32 BOM); fail closed on binaries/corrupt encodings."""
    if not raw_bytes:
        return DecodedSourceResult(ok=True, text="", encoding="utf-8")

    encoding = "utf-8"
    decode_codec = "utf-8"
    payload = raw_bytes
    bom_unicode = False

    if raw_bytes.startswith(b"\xff\xfe\x00\x00"):
        encoding = "utf-32-le"
        decode_codec = "utf-32-le"
        payload = raw_bytes[4:]
        bom_unicode = True
    elif raw_bytes.startswith(b"\x00\x00\xfe\xff"):
        encoding = "utf-32-be"
        decode_codec = "utf-32-be"
        payload = raw_bytes[4:]
        bom_unicode = True
    elif raw_bytes.startswith(b"\xff\xfe"):
        encoding = "utf-16-le"
        decode_codec = "utf-16-le"
        payload = raw_bytes[2:]
        bom_unicode = True
    elif raw_bytes.startswith(b"\xfe\xff"):
        encoding = "utf-16-be"
        decode_codec = "utf-16-be"
        payload = raw_bytes[2:]
        bom_unicode = True
    elif raw_bytes.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-bom"
        decode_codec = "utf-8"
        payload = raw_bytes[3:]

    # NUL byte check in leading 8 KiB detects disguised binaries (skip for BOM UTF-16/UTF-32)
    if not bom_unicode and b"\x00" in raw_bytes[:8192]:
        return DecodedSourceResult(
            ok=False,
            is_binary=True,
            skip_reason="binary_content",
        )

    try:
        decoded = payload.decode(decode_codec, errors="strict")
    except UnicodeDecodeError:
        return DecodedSourceResult(
            ok=False,
            is_binary=False,
            skip_reason="unsupported_encoding",
        )

    # Reject disallowed control characters that indicate binary or corrupted streams
    for ch in decoded:
        code = ord(ch)
        if code < 32 and ch not in ("\t", "\n", "\r"):
            return DecodedSourceResult(
                ok=False,
                is_binary=True,
                skip_reason="binary_content",
            )

    return DecodedSourceResult(ok=True, text=decoded, encoding=encoding)
