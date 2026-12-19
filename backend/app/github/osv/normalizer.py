"""Deterministic OSV ecosystem mapping, exact-version verification, and advisory normalization."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app.github.dependencies.base import (
    ECOSYSTEM_CARGO,
    ECOSYSTEM_COMPOSER,
    ECOSYSTEM_GO,
    ECOSYSTEM_MAVEN,
    ECOSYSTEM_NPM,
    ECOSYSTEM_NUGET,
    ECOSYSTEM_PYPI,
    VERSION_LOCKFILE,
    VERSION_MANIFEST_RANGE_ONLY,
    VERSION_PINNED_MANIFEST,
    VERSION_UNAVAILABLE,
    VERSION_UNRESOLVED_VARIABLE,
    clamp_str,
)

SUPPORTED_OSV_ECOSYSTEMS = frozenset(
    {
        ECOSYSTEM_NPM,
        ECOSYSTEM_PYPI,
        ECOSYSTEM_MAVEN,
        ECOSYSTEM_NUGET,
        ECOSYSTEM_COMPOSER,
        ECOSYSTEM_CARGO,
        ECOSYSTEM_GO,
    }
)

_EXACT_VERSION_SOURCES = frozenset({VERSION_LOCKFILE, VERSION_PINNED_MANIFEST})
_PEP503_SEP_RE = re.compile(r"[-_.]+")
_GO_LEADING_V_RE = re.compile(r"^v([0-9]+\.[0-9]+.*)$")
_NON_EXACT_VERSION_TOKEN_RE = re.compile(
    r"(?:\^|~|\*|>=|<=|>|<|\|\||,|\[|\]|\(|\)|\$\{|\s|git\+|file:|workspace:|http://|https://)",
    re.IGNORECASE,
)
_HTML_TAG_STRIP_RE = re.compile(r"</?(?:script|style|iframe|object|embed|form)[^>]*>", re.IGNORECASE)
_URL_USERINFO_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)([^/\s@]+)@")

MAX_SUMMARY_CHARS = 512
MAX_DETAILS_CHARS = 16_000
MAX_REFERENCES = 25
MAX_AFFECTED_RANGES = 20
MAX_EVENTS_PER_RANGE = 40
MAX_FIXED_VERSIONS = 40
MAX_ALIASES = 50


@dataclass(frozen=True, slots=True)
class OsvDependencyEligibility:
    """Result of strict exact-version verification for a repository dependency."""

    eligible: bool
    skip_reason: str | None = None
    osv_ecosystem: str | None = None
    osv_package_name: str | None = None
    osv_version: str | None = None


@dataclass(frozen=True, slots=True)
class NormalizedOsvAdvisory:
    """Normalized, sanitized, bounded advisory representation safe to persist and serve."""

    osv_id: str
    aliases: tuple[str, ...]
    cve_ids: tuple[str, ...]
    ghsa_ids: tuple[str, ...]
    summary: str | None
    details: str | None
    severity: str
    cvss_score: float | None
    cvss_vector: str | None
    cvss_type: str | None
    affected_ranges: list[dict[str, Any]]
    fixed_versions: list[str]
    references: list[dict[str, str]]
    published_at: datetime | None
    modified_at: datetime | None
    is_abbreviated: bool = False


def normalize_osv_package_name(
    *,
    ecosystem: str,
    package_name: str,
    normalized_name: str,
) -> str:
    """Return canonical package identifier expected by OSV for the target ecosystem."""
    if ecosystem == ECOSYSTEM_PYPI:
        base = (normalized_name or package_name).strip()
        return clamp_str(_PEP503_SEP_RE.sub("-", base).lower(), 255) or ""
    if ecosystem in (ECOSYSTEM_NPM, ECOSYSTEM_CARGO, ECOSYSTEM_COMPOSER):
        return clamp_str((normalized_name or package_name).strip().lower(), 255) or ""
    if ecosystem in (ECOSYSTEM_GO, ECOSYSTEM_MAVEN, ECOSYSTEM_NUGET):
        return clamp_str((package_name or normalized_name).strip(), 255) or ""
    return clamp_str((normalized_name or package_name).strip(), 255) or ""


def normalize_osv_query_version(*, ecosystem: str, resolved_version: str) -> str:
    """Normalize exact version syntax per OSV ecosystem while keeping provenance untouched."""
    cleaned = resolved_version.strip()
    if ecosystem == ECOSYSTEM_GO:
        m = _GO_LEADING_V_RE.match(cleaned)
        if m:
            return m.group(1)[:128]
    return cleaned[:128]


def evaluate_dependency_for_osv(
    *,
    ecosystem: str,
    package_name: str,
    normalized_name: str,
    resolved_version: str | None,
    version_source: str,
) -> OsvDependencyEligibility:
    """Enforce strict exact-version matching rules prior to querying OSV."""
    if ecosystem not in SUPPORTED_OSV_ECOSYSTEMS:
        return OsvDependencyEligibility(eligible=False, skip_reason="unsupported_ecosystem")

    if version_source == VERSION_MANIFEST_RANGE_ONLY:
        return OsvDependencyEligibility(eligible=False, skip_reason="unpinned_version_range")
    if version_source == VERSION_UNRESOLVED_VARIABLE:
        return OsvDependencyEligibility(eligible=False, skip_reason="unresolved_variable")
    if version_source == VERSION_UNAVAILABLE:
        return OsvDependencyEligibility(eligible=False, skip_reason="missing_resolved_version")
    if version_source not in _EXACT_VERSION_SOURCES:
        return OsvDependencyEligibility(
            eligible=False, skip_reason="untrusted_version_provenance"
        )

    if resolved_version is None or not resolved_version.strip():
        return OsvDependencyEligibility(eligible=False, skip_reason="missing_resolved_version")

    ver = resolved_version.strip()
    if len(ver) > 128 or "\x00" in ver or any(ord(ch) < 32 or ord(ch) == 127 for ch in ver):
        return OsvDependencyEligibility(eligible=False, skip_reason="invalid_resolved_version")

    low = ver.lower()
    if low in ("latest", "stable", "nightly", "edge", "head", "main", "master", "*"):
        return OsvDependencyEligibility(
            eligible=False, skip_reason="approximate_or_range_version"
        )

    if _NON_EXACT_VERSION_TOKEN_RE.search(ver):
        return OsvDependencyEligibility(
            eligible=False, skip_reason="approximate_or_range_version"
        )

    if ver.startswith("==") or ver.startswith("=") or (ver.endswith(".x") or ver.endswith(".X")):
        return OsvDependencyEligibility(
            eligible=False, skip_reason="approximate_or_range_version"
        )

    osv_pkg = normalize_osv_package_name(
        ecosystem=ecosystem,
        package_name=package_name,
        normalized_name=normalized_name,
    )
    if not osv_pkg:
        return OsvDependencyEligibility(eligible=False, skip_reason="missing_package_name")

    osv_ver = normalize_osv_query_version(ecosystem=ecosystem, resolved_version=ver)
    return OsvDependencyEligibility(
        eligible=True,
        osv_ecosystem=ecosystem,
        osv_package_name=osv_pkg,
        osv_version=osv_ver,
    )


def sanitize_advisory_text(raw_value: Any, *, max_len: int) -> str | None:
    """Remove control characters, unsafe executable tags, and embedded URL credentials."""
    if not isinstance(raw_value, str):
        return None
    cleaned = "".join(
        ch for ch in raw_value if ch in ("\n", "\t") or (ord(ch) >= 32 and ord(ch) != 127)
    )
    cleaned = _HTML_TAG_STRIP_RE.sub("", cleaned)
    cleaned = _URL_USERINFO_RE.sub(r"\1[REDACTED]@", cleaned)
    cleaned = cleaned.strip()
    if not cleaned:
        return None
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 3].rstrip() + "..."


def sanitize_https_references(raw_refs: Any) -> list[dict[str, str]]:
    """Validate OSV reference URLs, accepting strict HTTPS URLs without credentials."""
    if not isinstance(raw_refs, list):
        return []
    seen_urls: set[str] = set()
    cleaned: list[dict[str, str]] = []
    for item in raw_refs:
        if not isinstance(item, dict):
            continue
        raw_url = item.get("url")
        if not isinstance(raw_url, str):
            continue
        candidate = raw_url.strip()
        if (
            not candidate
            or len(candidate) > 512
            or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in candidate)
        ):
            continue
        try:
            parts = urlsplit(candidate)
        except ValueError:
            continue
        if parts.scheme.lower() != "https" or not parts.hostname:
            continue
        # Rebuild clean HTTPS URL without embedded userinfo credentials
        host = parts.hostname
        netloc = f"{host}:{parts.port}" if parts.port else host
        normalized_url = urlunsplit(("https", netloc, parts.path or "", parts.query, parts.fragment))
        if normalized_url in seen_urls:
            continue
        seen_urls.add(normalized_url)
        ref_type_raw = item.get("type")
        ref_type = (
            clamp_str(str(ref_type_raw).upper(), 32)
            if isinstance(ref_type_raw, str) and ref_type_raw.strip()
            else "WEB"
        ) or "WEB"
        cleaned.append({"type": ref_type, "url": normalized_url})
        if len(cleaned) >= MAX_REFERENCES:
            break
    return cleaned


def _parse_iso_datetime(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _round_up_cvss_1_decimal(val: float) -> float:
    return math.ceil(val * 10.0 - 1e-9) / 10.0


def compute_cvss_v3_base_score(vector: str) -> float | None:
    """Compute exact FIRST.org CVSS 3.0 / 3.1 base score from a supplied vector string."""
    if not isinstance(vector, str):
        return None
    cleaned = vector.strip()
    if not (cleaned.startswith("CVSS:3.0/") or cleaned.startswith("CVSS:3.1/")):
        return None
    parts = cleaned.split("/")[1:]
    metrics: dict[str, str] = {}
    for seg in parts:
        if ":" not in seg:
            return None
        k, v = seg.split(":", 1)
        metrics[k] = v

    try:
        av_map = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}
        ac_map = {"L": 0.77, "H": 0.44}
        ui_map = {"N": 0.85, "R": 0.62}
        cia_map = {"N": 0.0, "L": 0.22, "H": 0.56}
        scope = metrics["S"]
        if scope not in ("U", "C"):
            return None
        pr_map_u = {"N": 0.85, "L": 0.62, "H": 0.27}
        pr_map_c = {"N": 0.85, "L": 0.68, "H": 0.5}
        av = av_map[metrics["AV"]]
        ac = ac_map[metrics["AC"]]
        pr = (pr_map_c if scope == "C" else pr_map_u)[metrics["PR"]]
        ui = ui_map[metrics["UI"]]
        c = cia_map[metrics["C"]]
        i = cia_map[metrics["I"]]
        a = cia_map[metrics["A"]]
    except KeyError:
        return None

    iss = 1.0 - ((1.0 - c) * (1.0 - i) * (1.0 - a))
    if iss <= 0.0:
        return 0.0
    if scope == "U":
        impact = 6.42 * iss
    else:
        impact = 7.52 * (iss - 0.029) - 3.25 * math.pow(iss - 0.02, 15)
    if impact <= 0.0:
        return 0.0
    exploitability = 8.22 * av * ac * pr * ui
    raw_score = (
        min(impact + exploitability, 10.0)
        if scope == "U"
        else min(1.08 * (impact + exploitability), 10.0)
    )
    return _round_up_cvss_1_decimal(raw_score)


def _severity_from_cvss_score(score: float) -> str:
    if score >= 9.0:
        return "CRITICAL"
    if score >= 7.0:
        return "HIGH"
    if score >= 4.0:
        return "MEDIUM"
    if score > 0.0:
        return "LOW"
    return "LOW"


def _normalize_qualitative_severity(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    up = raw.strip().upper()
    if up in ("CRITICAL", "HIGH", "MEDIUM", "LOW"):
        return up
    if up == "MODERATE":
        return "MEDIUM"
    return None


def _extract_severity_and_cvss(raw: dict[str, Any]) -> tuple[str, float | None, str | None, str | None]:
    best_score: float | None = None
    best_vector: str | None = None
    best_type: str | None = None

    sev_list = raw.get("severity")
    if isinstance(sev_list, list):
        for entry in sev_list:
            if not isinstance(entry, dict):
                continue
            sev_type = clamp_str(str(entry.get("type") or ""), 32)
            raw_score = entry.get("score")
            if isinstance(raw_score, (int, float)) and not isinstance(raw_score, bool):
                num = float(raw_score)
                if 0.0 <= num <= 10.0 and (best_score is None or num > best_score):
                    best_score = round(num, 1)
                    best_type = sev_type
            elif isinstance(raw_score, str) and raw_score.strip():
                vec = clamp_str(raw_score.strip(), 255)
                parsed_score = compute_cvss_v3_base_score(vec or "")
                if parsed_score is not None:
                    if best_score is None or parsed_score > best_score:
                        best_score = parsed_score
                        best_vector = vec
                        best_type = sev_type
                elif best_vector is None:
                    best_vector = vec
                    best_type = sev_type

    db_spec = raw.get("database_specific")
    if best_score is None and isinstance(db_spec, dict):
        for key in ("cvss_score", "cvssScore"):
            val = db_spec.get(key)
            if isinstance(val, (int, float)) and not isinstance(val, bool) and 0.0 <= float(val) <= 10.0:
                best_score = round(float(val), 1)
                break
        if best_vector is None:
            vec_val = db_spec.get("cvss_vector")
            if isinstance(vec_val, str) and vec_val.strip():
                best_vector = clamp_str(vec_val.strip(), 255)
                parsed = compute_cvss_v3_base_score(best_vector or "")
                if parsed is not None and best_score is None:
                    best_score = parsed

    if best_score is not None:
        return _severity_from_cvss_score(best_score), best_score, best_vector, best_type

    if isinstance(db_spec, dict):
        qual = _normalize_qualitative_severity(db_spec.get("severity"))
        if qual is not None:
            return qual, None, best_vector, best_type

    affected = raw.get("affected")
    if isinstance(affected, list):
        for aff in affected:
            if not isinstance(aff, dict):
                continue
            eco_spec = aff.get("ecosystem_specific")
            if isinstance(eco_spec, dict):
                qual = _normalize_qualitative_severity(eco_spec.get("severity"))
                if qual is not None:
                    return qual, None, best_vector, best_type
            aff_db = aff.get("database_specific")
            if isinstance(aff_db, dict):
                qual = _normalize_qualitative_severity(aff_db.get("severity"))
                if qual is not None:
                    return qual, None, best_vector, best_type

    return "UNKNOWN", None, best_vector, best_type


def _extract_affected_and_fixed(
    raw: dict[str, Any],
    *,
    target_ecosystem: str | None = None,
    target_package: str | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    raw_affected = raw.get("affected")
    if not isinstance(raw_affected, list):
        return [], []

    normalized_ranges: list[dict[str, Any]] = []
    fixed_versions: list[str] = []
    seen_fixed: set[str] = set()

    target_eco_low = target_ecosystem.lower() if target_ecosystem else None
    target_pkg_low = target_package.lower() if target_package else None

    for aff in raw_affected:
        if not isinstance(aff, dict):
            continue
        pkg_info = aff.get("package") if isinstance(aff.get("package"), dict) else {}
        aff_eco = clamp_str(str(pkg_info.get("ecosystem") or ""), 64)
        aff_name = clamp_str(str(pkg_info.get("name") or ""), 255)
        if target_eco_low and aff_eco and aff_eco.lower() != target_eco_low:
            continue
        if target_pkg_low and aff_name and aff_name.lower() != target_pkg_low:
            # Skip unrelated packages inside multi-package advisories when scoped cleanly
            if any(
                isinstance(a, dict)
                and isinstance(a.get("package"), dict)
                and str(a["package"].get("name") or "").lower() == target_pkg_low
                for a in raw_affected
            ):
                continue

        ranges = aff.get("ranges")
        if isinstance(ranges, list):
            for rng in ranges:
                if not isinstance(rng, dict):
                    continue
                rng_type = clamp_str(str(rng.get("type") or "SEMVER"), 32) or "SEMVER"
                raw_events = rng.get("events")
                clean_events: list[dict[str, str]] = []
                if isinstance(raw_events, list):
                    for ev in raw_events[:MAX_EVENTS_PER_RANGE]:
                        if not isinstance(ev, dict):
                            continue
                        ev_clean: dict[str, str] = {}
                        for key in ("introduced", "fixed", "last_affected", "limit"):
                            val = ev.get(key)
                            if isinstance(val, str) and val.strip():
                                clamped = clamp_str(val.strip(), 128)
                                if clamped:
                                    ev_clean[key] = clamped
                        if ev_clean:
                            clean_events.append(ev_clean)
                            fixed_val = ev_clean.get("fixed")
                            if fixed_val and fixed_val not in seen_fixed and len(fixed_versions) < MAX_FIXED_VERSIONS:
                                seen_fixed.add(fixed_val)
                                fixed_versions.append(fixed_val)
                if len(normalized_ranges) < MAX_AFFECTED_RANGES:
                    normalized_ranges.append(
                        {
                            "ecosystem": aff_eco,
                            "package": aff_name,
                            "type": rng_type,
                            "events": clean_events,
                        }
                    )

    return normalized_ranges, fixed_versions


def normalize_osv_advisory(
    raw: dict[str, Any],
    *,
    target_ecosystem: str | None = None,
    target_package: str | None = None,
) -> NormalizedOsvAdvisory:
    """Normalize and sanitize a raw OSV advisory payload strictly without inventing fields."""
    osv_id = clamp_str(str(raw.get("id") or ""), 128) or ""
    if not osv_id:
        raise ValueError("OSV advisory is missing required 'id'.")

    raw_keys = set(raw.keys())
    is_abbreviated = raw_keys.issubset({"id", "modified", "schema_version"})

    aliases_list: list[str] = []
    cve_ids: list[str] = []
    ghsa_ids: list[str] = []
    seen_aliases: set[str] = set()

    if osv_id.upper().startswith("CVE-"):
        cve_ids.append(osv_id.upper())
    elif osv_id.upper().startswith("GHSA-"):
        ghsa_ids.append(osv_id)

    raw_aliases = raw.get("aliases")
    if isinstance(raw_aliases, list):
        for item in raw_aliases[:MAX_ALIASES]:
            if not isinstance(item, str):
                continue
            alias = clamp_str(item.strip(), 128)
            if not alias or alias in seen_aliases:
                continue
            seen_aliases.add(alias)
            aliases_list.append(alias)
            up = alias.upper()
            if up.startswith("CVE-") and up not in cve_ids:
                cve_ids.append(up)
            elif up.startswith("GHSA-") and alias not in ghsa_ids:
                ghsa_ids.append(alias)

    severity, cvss_score, cvss_vector, cvss_type = _extract_severity_and_cvss(raw)
    affected_ranges, fixed_versions = _extract_affected_and_fixed(
        raw,
        target_ecosystem=target_ecosystem,
        target_package=target_package,
    )

    return NormalizedOsvAdvisory(
        osv_id=osv_id,
        aliases=tuple(aliases_list),
        cve_ids=tuple(cve_ids),
        ghsa_ids=tuple(ghsa_ids),
        summary=sanitize_advisory_text(raw.get("summary"), max_len=MAX_SUMMARY_CHARS),
        details=sanitize_advisory_text(raw.get("details"), max_len=MAX_DETAILS_CHARS),
        severity=severity,
        cvss_score=cvss_score,
        cvss_vector=cvss_vector,
        cvss_type=cvss_type,
        affected_ranges=affected_ranges,
        fixed_versions=fixed_versions,
        references=sanitize_https_references(raw.get("references")),
        published_at=_parse_iso_datetime(raw.get("published")),
        modified_at=_parse_iso_datetime(raw.get("modified")),
        is_abbreviated=is_abbreviated,
    )
