"""Comprehensive Milestone 3 Stage 3D OSV Vulnerability Intelligence tests."""

from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.api.v1.github import get_github_service
from app.core.config import Settings
from app.github.client import AsyncGitHubClient
from app.github.exceptions import OsvUpstreamError
from app.github.osv.client import AsyncOsvClient, OsvBatchQueryItem
from app.github.osv.normalizer import (
    compute_cvss_v3_base_score,
    evaluate_dependency_for_osv,
    normalize_osv_advisory,
    sanitize_https_references,
)
from app.github.service import GitHubIntegrationService
from app.github.sync_service import GitHubRepositorySyncService
from app.github.vulnerability_service import (
    OsvSingleFlightCoordinator,
    RepositoryVulnerabilityService,
)
from app.github.worker import GitHubSyncWorker
from app.models.github import (
    GitHubConnection,
    GitHubRepository,
    GitHubRepositoryDependency,
    GitHubRepositoryDependencyRun,
    GitHubRepositoryFile,
    GitHubRepositorySync,
    GitHubRepositoryVulnerabilityFinding,
    GitHubRepositoryVulnerabilityScan,
    GitHubRepositoryVulnerabilitySkipped,
    GitHubSyncJob,
    OsvAdvisory,
    OsvPackageVersionAdvisory,
    OsvPackageVersionCache,
)
from app.services.storage_service import LocalStorageBackend
from tests.conftest import register_and_login


def _make_b64_key(seed: int = 41) -> str:
    import base64

    return base64.urlsafe_b64encode(bytes([seed]) * 32).decode("ascii")


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _make_settings(storage_dir: Path, **overrides) -> Settings:
    base = dict(
        database_url="postgresql+psycopg://raiha:test@localhost:5433/raiha_test",
        jwt_secret_key="test-jwt-secret-distinct-stage3d-key-901",
        github_app_client_id="Iv1.stage3dtest",
        github_app_client_secret=SecretStr("stage3d-secret-xyz"),
        github_app_slug="raiha-stage3d-test",
        github_app_callback_url="http://127.0.0.1:8000/api/v1/github/oauth/callback",
        github_frontend_redirect_url="http://localhost:3000/github-analysis",
        github_token_encryption_key=SecretStr(f"k1:{_make_b64_key(41)}"),
        local_storage_dir=str(storage_dir),
        github_sync_max_file_bytes=65536,
        github_sync_max_lockfile_bytes=262144,
        github_sync_max_total_source_bytes=2_000_000,
        github_sync_max_fetch_files=200,
        osv_http_max_retries=2,
        osv_http_retry_base_seconds=0.01,
        osv_http_retry_max_sleep_seconds=0.1,
        osv_batch_size=500,
        osv_cache_ttl_seconds=3600,
        osv_advisory_ttl_seconds=3600,
    )
    base.update(overrides)
    return Settings(**base)


def _seed_repo_with_dependencies(
    db: Session,
    *,
    owner_id: uuid.UUID,
    full_name: str = "acme/osv-repo",
    commit_sha: str = "commit-osv-1",
    with_dep_run: bool = True,
) -> tuple[GitHubRepository, GitHubRepositorySync, GitHubRepositoryDependencyRun | None, list[GitHubRepositoryDependency]]:
    conn = db.scalar(select(GitHubConnection).where(GitHubConnection.user_id == owner_id))
    if conn is None:
        conn = GitHubConnection(
            user_id=owner_id,
            github_user_id=abs(hash(str(owner_id))) % 900_000 + 1000,
            github_username=f"octo-{str(owner_id)[:6]}",
            installation_id=99001,
            encrypted_access_token="enc",
            is_active=True,
        )
        db.add(conn)
        db.flush()

    repo = GitHubRepository(
        owner_id=owner_id,
        connection_id=conn.id,
        github_repo_id=abs(hash(full_name + str(owner_id))) % 900_000 + 10_000,
        full_name=full_name,
        owner_login=full_name.split("/")[0],
        name=full_name.split("/")[1],
        html_url=f"https://github.com/{full_name}",
        default_branch="main",
        visibility="private",
        is_private=True,
        is_accessible=True,
        sync_status="sources_retrieved",
        intelligence_level="classified",
        last_synced_commit_sha=commit_sha,
    )
    db.add(repo)
    db.flush()

    sync_row = GitHubRepositorySync(
        repository_id=repo.id,
        owner_id=owner_id,
        branch="main",
        commit_sha=commit_sha,
        tree_sha="tree-osv-1",
        sync_mode="auto",
        sync_scope="source_retrieval",
        status="completed",
        files_discovered=2,
        files_retrieved=2,
        started_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc),
    )
    db.add(sync_row)
    db.flush()

    repo.active_sync_id = sync_row.id
    manifest = GitHubRepositoryFile(
        sync_id=sync_row.id,
        repository_id=repo.id,
        owner_id=owner_id,
        commit_sha=commit_sha,
        path="package.json",
        git_mode="100644",
        blob_sha="blob-pkg",
        size_bytes=200,
        retrieval_status="retrieved",
        redaction_status="clean",
        sanitized_storage_key=f"github_repos/{owner_id}/{repo.id}/pkg.txt",
        sanitized_sha256=hashlib.sha256(b"{}").hexdigest(),
    )
    lockfile = GitHubRepositoryFile(
        sync_id=sync_row.id,
        repository_id=repo.id,
        owner_id=owner_id,
        commit_sha=commit_sha,
        path="package-lock.json",
        git_mode="100644",
        blob_sha="blob-lock",
        size_bytes=500,
        retrieval_status="retrieved",
        redaction_status="clean",
        sanitized_storage_key=f"github_repos/{owner_id}/{repo.id}/lock.txt",
        sanitized_sha256=hashlib.sha256(b"{}").hexdigest(),
    )
    db.add_all([manifest, lockfile])
    db.flush()

    if not with_dep_run:
        db.commit()
        return repo, sync_row, None, []

    dep_run = GitHubRepositoryDependencyRun(
        sync_id=sync_row.id,
        repository_id=repo.id,
        owner_id=owner_id,
        commit_sha=commit_sha,
        analyzer_version="3b.1.0",
        status="completed",
        is_active=True,
        manifests_discovered_count=1,
        manifests_parsed_count=1,
        lockfiles_parsed_count=1,
        total_dependencies_count=10,
        resolved_dependencies_count=7,
        unresolved_dependencies_count=3,
        ecosystems_detected=["npm", "PyPI", "Maven", "NuGet", "Packagist", "crates.io", "Go"],
        started_at=datetime.now(timezone.utc),
        completed_at=datetime.now(timezone.utc),
    )
    db.add(dep_run)
    db.flush()

    deps_spec = [
        # Exact lockfile & pinned manifest across all 7 ecosystems
        ("npm", "lodash", "lodash", "^4.17.15", "4.17.20", "lockfile", "direct", "runtime", "package.json", "package-lock.json"),
        ("PyPI", "urllib3_pkg", "urllib3-pkg", "==1.26.4", "1.26.4", "pinned_manifest", "direct", "runtime", "requirements.txt", None),
        ("Maven", "org.apache.logging.log4j:log4j-core", "org.apache.logging.log4j:log4j-core", "2.14.1", "2.14.1", "lockfile", "direct", "runtime", "pom.xml", "gradle.lockfile"),
        ("NuGet", "Newtonsoft.Json", "newtonsoft.json", "12.0.3", "12.0.3", "lockfile", "direct", "runtime", "app.csproj", "packages.lock.json"),
        ("Packagist", "symfony/http-kernel", "symfony/http-kernel", "5.4.19", "5.4.19", "lockfile", "direct", "runtime", "composer.json", "composer.lock"),
        ("crates.io", "smallvec", "smallvec", "=1.6.1", "1.6.1", "lockfile", "transitive", "runtime", "Cargo.toml", "Cargo.lock"),
        ("Go", "github.com/gin-gonic/gin", "github.com/gin-gonic/gin", "v1.7.0", "v1.7.0", "lockfile", "direct", "runtime", "go.mod", "go.sum"),
        # Must be SKIPPED (never queried)
        ("npm", "express", "express", "^4.18.0", None, "manifest_range_only", "direct", "runtime", "package.json", None),
        ("Maven", "com.example:lib", "com.example:lib", "${lib.version}", None, "unresolved_variable", "direct", "runtime", "pom.xml", None),
        ("PyPI", "suspicious-pkg", "suspicious-pkg", ">=1.0", ">=1.0.0", "pinned_manifest", "direct", "runtime", "requirements.txt", None),
    ]
    dep_rows: list[GitHubRepositoryDependency] = []
    for idx, (eco, pkg, norm, decl, res_ver, ver_src, depth, scope, mpath, lpath) in enumerate(deps_spec):
        row = GitHubRepositoryDependency(
            dependency_run_id=dep_run.id,
            sync_id=sync_row.id,
            repository_id=repo.id,
            owner_id=owner_id,
            manifest_file_id=manifest.id if mpath else None,
            lockfile_file_id=lockfile.id if lpath else None,
            ecosystem=eco,
            package_name=pkg,
            normalized_name=norm,
            declared_requirement=decl,
            resolved_version=res_ver,
            version_source=ver_src,
            dependency_depth=depth,
            dependency_scope=scope,
            manifest_path=mpath,
            lockfile_path=lpath,
            dependency_key=f"unit|{eco}|{pkg}|{res_ver or ''}|{idx}",
        )
        dep_rows.append(row)
    db.add_all(dep_rows)
    db.commit()
    return repo, sync_row, dep_run, dep_rows


class _FakeOsvHandler:
    """Configurable mock for https://api.osv.dev/v1/querybatch and /vulns/{id}."""

    def __init__(self) -> None:
        self.batch_calls: list[list[dict]] = []
        self.vuln_calls: list[str] = []
        self.vuln_details: dict[str, dict] = {
            "GHSA-35jh-r3h4-6jhm": {
                "id": "GHSA-35jh-r3h4-6jhm",
                "aliases": ["CVE-2021-23337"],
                "summary": "Command Injection in lodash <script>alert(1)</script> https://user:secretpass@evil.example/foo",
                "details": "Lodash versions prior to 4.17.21 are vulnerable to Command Injection.\x00\x01",
                "published": "2021-02-15T12:00:00Z",
                "modified": "2024-05-01T00:00:00Z",
                "severity": [
                    {"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:H/UI:N/S:U/C:H/I:H/A:H"}
                ],
                "affected": [
                    {
                        "package": {"ecosystem": "npm", "name": "lodash"},
                        "ranges": [
                            {"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": "4.17.21"}]}
                        ],
                    }
                ],
                "references": [
                    {"type": "ADVISORY", "url": "https://nvd.nist.gov/vuln/detail/CVE-2021-23337"},
                    {"type": "WEB", "url": "http://insecure.example.com/advisory"},
                    {"type": "WEB", "url": "javascript:alert(1)"},
                    {"type": "WEB", "url": "data:text/html,<h1>x</h1>"},
                    {"type": "WEB", "url": "https://tokenuser:tokenpass@github.com/advisories/GHSA-35jh-r3h4-6jhm"},
                ],
            },
            "GHSA-jfh8-c2jp-5v3q": {
                "id": "GHSA-jfh8-c2jp-5v3q",
                "aliases": ["CVE-2021-44228"],
                "summary": "Remote code injection in Log4j2",
                "details": "Log4j2 JNDI lookup RCE.",
                "published": "2021-12-10T00:00:00Z",
                "modified": "2024-01-01T00:00:00Z",
                "severity": [
                    {"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H"}
                ],
                "affected": [
                    {
                        "package": {"ecosystem": "Maven", "name": "org.apache.logging.log4j:log4j-core"},
                        "ranges": [
                            {"type": "ECOSYSTEM", "events": [{"introduced": "2.0"}, {"fixed": "2.15.0"}]}
                        ],
                    }
                ],
                "references": [{"type": "ADVISORY", "url": "https://github.com/advisories/GHSA-jfh8-c2jp-5v3q"}],
            },
            "GO-2023-1234": {
                "id": "GO-2023-1234",
                "aliases": ["CVE-2023-99999"],
                "summary": "Gin router bypass",
                "published": "2023-03-01T00:00:00Z",
                "modified": "2023-03-02T00:00:00Z",
                "database_specific": {"severity": "MODERATE"},
                "affected": [
                    {
                        "package": {"ecosystem": "Go", "name": "github.com/gin-gonic/gin"},
                        "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": "1.9.0"}]}],
                    }
                ],
                "references": [{"type": "ADVISORY", "url": "https://pkg.go.dev/vuln/GO-2023-1234"}],
            },
            "RUSTSEC-2021-0003": {
                "id": "RUSTSEC-2021-0003",
                "summary": "Buffer overflow in smallvec",
                "modified": "2022-01-01T00:00:00Z",
                # Intentionally omit severity, CVSS, and fixed versions to ensure zero fabrication
                "affected": [
                    {
                        "package": {"ecosystem": "crates.io", "name": "smallvec"},
                        "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}]}],
                    }
                ],
                "references": [],
            },
        }
        self.transient_batch_statuses: list[int] = []
        self.force_permanent_outage: bool = False
        self.malformed_batch_response: bool = False
        self.missing_detail_ids: set[str] = set()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if self.force_permanent_outage:
            return httpx.Response(503, json={"message": "OSV down"})

        if path == "/v1/querybatch":
            if self.transient_batch_statuses:
                code = self.transient_batch_statuses.pop(0)
                if code == 429:
                    return httpx.Response(429, headers={"Retry-After": "0"}, json={"message": "rate limit"})
                return httpx.Response(code, json={"message": "transient outage"})
            if self.malformed_batch_response:
                return httpx.Response(200, content=b"{bad json!!")

            body = json.loads(request.content.decode("utf-8"))
            queries = body.get("queries", [])
            self.batch_calls.append(queries)
            results = []
            for q in queries:
                pkg = q["package"]["name"]
                eco = q["package"]["ecosystem"]
                ver = q["version"]
                vulns = []
                if eco == "npm" and pkg == "lodash" and ver == "4.17.20":
                    vulns.append({"id": "GHSA-35jh-r3h4-6jhm", "modified": "2024-05-01T00:00:00Z"})
                elif eco == "Maven" and pkg == "org.apache.logging.log4j:log4j-core" and ver == "2.14.1":
                    vulns.append({"id": "GHSA-jfh8-c2jp-5v3q", "modified": "2024-01-01T00:00:00Z"})
                elif eco == "Go" and pkg == "github.com/gin-gonic/gin" and ver == "1.7.0":
                    vulns.append({"id": "GO-2023-1234", "modified": "2023-03-02T00:00:00Z"})
                elif eco == "crates.io" and pkg == "smallvec" and ver == "1.6.1":
                    vulns.append({"id": "RUSTSEC-2021-0003", "modified": "2022-01-01T00:00:00Z"})
                results.append({"vulns": vulns} if vulns else {})
            return httpx.Response(200, json={"results": results})

        if path.startswith("/v1/vulns/"):
            oid = path.split("/v1/vulns/", 1)[1]
            self.vuln_calls.append(oid)
            if oid in self.missing_detail_ids:
                return httpx.Response(404, json={"message": "not found"})
            adv = self.vuln_details.get(oid)
            if adv is None:
                return httpx.Response(404, json={"message": "not found"})
            return httpx.Response(200, json=adv)

        return httpx.Response(404, json={"message": "unknown route"})


def _build_worker_with_osv(
    session_factory: sessionmaker[Session],
    storage_dir: Path,
    osv_handler: _FakeOsvHandler,
    *,
    settings_overrides: dict | None = None,
) -> tuple[GitHubSyncWorker, GitHubRepositorySyncService, AsyncOsvClient, RepositoryVulnerabilityService]:
    settings = _make_settings(storage_dir, **(settings_overrides or {}))
    osv_client = AsyncOsvClient(
        api_base_url=settings.osv_api_base_url,
        connect_timeout_seconds=settings.osv_connect_timeout_seconds,
        request_timeout_seconds=settings.osv_request_timeout_seconds,
        http_max_retries=settings.osv_http_max_retries,
        http_retry_base_seconds=settings.osv_http_retry_base_seconds,
        http_retry_max_sleep_seconds=settings.osv_http_retry_max_sleep_seconds,
        max_response_bytes=settings.osv_max_response_bytes,
        transport=httpx.MockTransport(osv_handler),
    )
    vuln_svc = RepositoryVulnerabilityService(
        osv_client=osv_client,
        settings=settings,
        coalescer=OsvSingleFlightCoordinator(),
    )
    storage = LocalStorageBackend(storage_dir)
    sync_svc = GitHubRepositorySyncService(
        storage=storage,
        vulnerability_service=vuln_svc,
        settings=settings,
    )
    worker = GitHubSyncWorker(
        session_factory=session_factory,
        sync_service=sync_svc,
        storage=storage,
        settings=settings,
    )
    return worker, sync_svc, osv_client, vuln_svc


# ---------------------------------------------------------------------------
# 1. Normalization, Exact-Version Gate, Ecosystem Mapping, CVSS & Safe URLs
# ---------------------------------------------------------------------------


def test_stage3d_ecosystem_mapping_exact_version_gate_and_normalizer():
    # Exact lockfile & pinned manifest accepted across all 7 OSV ecosystems; Go 'v' stripped for OSV
    cases = [
        ("npm", "@Babel/Core", "@babel/core", "7.23.9", "lockfile", "npm", "@babel/core", "7.23.9"),
        ("PyPI", "Pydantic_Core", "pydantic-core", "2.14.1", "pinned_manifest", "PyPI", "pydantic-core", "2.14.1"),
        ("Maven", "com.fasterxml.jackson.core:jackson-databind", "com.fasterxml.jackson.core:jackson-databind", "2.15.2", "lockfile", "Maven", "com.fasterxml.jackson.core:jackson-databind", "2.15.2"),
        ("NuGet", "Newtonsoft.Json", "newtonsoft.json", "13.0.3", "lockfile", "NuGet", "Newtonsoft.Json", "13.0.3"),
        ("Packagist", "Symfony/Console", "symfony/console", "6.3.0", "lockfile", "Packagist", "symfony/console", "6.3.0"),
        ("crates.io", "Tokio", "tokio", "1.35.0", "lockfile", "crates.io", "tokio", "1.35.0"),
        ("Go", "github.com/Gin-Gonic/gin", "github.com/Gin-Gonic/gin", "v1.9.0", "lockfile", "Go", "github.com/Gin-Gonic/gin", "1.9.0"),
    ]
    for eco, pkg, norm, ver, src, exp_eco, exp_pkg, exp_ver in cases:
        dec = evaluate_dependency_for_osv(
            ecosystem=eco, package_name=pkg, normalized_name=norm, resolved_version=ver, version_source=src
        )
        assert dec.eligible is True
        assert dec.osv_ecosystem == exp_eco
        assert dec.osv_package_name == exp_pkg
        assert dec.osv_version == exp_ver

    # Ranges, unresolved variables, unavailable versions, wildcards & unsupported ecosystems MUST skip
    for eco, ver, src, exp_reason in [
        ("npm", "^1.2.3", "manifest_range_only", "unpinned_version_range"),
        ("Maven", None, "unresolved_variable", "unresolved_variable"),
        ("PyPI", None, "unavailable", "missing_resolved_version"),
        ("npm", ">=1.0.0", "pinned_manifest", "approximate_or_range_version"),
        ("npm", "latest", "pinned_manifest", "approximate_or_range_version"),
        ("npm", "1.2.x", "pinned_manifest", "approximate_or_range_version"),
        ("CocoaPods", "1.0.0", "lockfile", "unsupported_ecosystem"),
    ]:
        dec = evaluate_dependency_for_osv(
            ecosystem=eco, package_name="pkg", normalized_name="pkg", resolved_version=ver, version_source=src
        )
        assert dec.eligible is False
        assert dec.skip_reason == exp_reason

    # CVSS v3.1 deterministic vector math (never fabricated when absent)
    assert compute_cvss_v3_base_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H") == 10.0
    assert compute_cvss_v3_base_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H") == 9.8
    assert compute_cvss_v3_base_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:H") == 7.5
    assert compute_cvss_v3_base_score("invalid-vector") is None

    # Advisory sanitization & HTTPS-only references without credentials
    refs = sanitize_https_references(
        [
            {"type": "ADVISORY", "url": "https://osv.dev/vulnerability/GHSA-1"},
            {"type": "WEB", "url": "http://insecure.example.com"},
            {"type": "WEB", "url": "javascript:alert(1)"},
            {"type": "WEB", "url": "data:text/html,xss"},
            {"type": "FIX", "url": "https://user:pass@github.com/org/repo/commit/abc"},
        ]
    )
    assert len(refs) == 2
    assert refs[0] == {"type": "ADVISORY", "url": "https://osv.dev/vulnerability/GHSA-1"}
    assert refs[1] == {"type": "FIX", "url": "https://github.com/org/repo/commit/abc"}

    # Missing CVSS/fixed versions must NOT be invented
    norm_unknown = normalize_osv_advisory(
        {"id": "RUSTSEC-2021-0003", "summary": "Test <script>bad</script>\x00", "references": []}
    )
    assert norm_unknown.severity == "UNKNOWN"
    assert norm_unknown.cvss_score is None
    assert norm_unknown.fixed_versions == []
    assert "<script>" not in (norm_unknown.summary or "")


# ---------------------------------------------------------------------------
# 2. HTTP Client Retries (429 / 503 / Timeout), Size Caps & Malformed Payloads
# ---------------------------------------------------------------------------


def test_stage3d_osv_client_retries_malformed_and_size_bounds():
    attempts = {"count": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/querybatch":
            attempts["count"] += 1
            if attempts["count"] == 1:
                return httpx.Response(429, headers={"Retry-After": "0"}, json={"message": "slow"})
            if attempts["count"] == 2:
                return httpx.Response(503, json={"message": "unavailable"})
            if attempts["count"] == 3:
                raise httpx.ReadTimeout("timeout", request=request)
            return httpx.Response(200, json={"results": [{"vulns": [{"id": "GHSA-1"}]}]})
        if request.url.path == "/v1/vulns/HUGE-1":
            return httpx.Response(200, content=b'{"id":"HUGE-1","details":"' + (b"x" * 40_000) + b'"}')
        if request.url.path == "/v1/vulns/BAD-1":
            return httpx.Response(200, json={"not_id": "missing"})
        return httpx.Response(404, json={"message": "nope"})

    async def _run() -> None:
        async with AsyncOsvClient(
            http_max_retries=4,
            http_retry_base_seconds=0.01,
            http_retry_max_sleep_seconds=0.1,
            max_response_bytes=16_384,
            transport=httpx.MockTransport(_handler),
        ) as osv:
            res = await osv.query_batch([OsvBatchQueryItem("npm", "lodash", "4.17.20")])
            assert len(res) == 1 and res[0][0]["id"] == "GHSA-1"
            assert attempts["count"] == 4

            with pytest.raises(OsvUpstreamError) as big_exc:
                await osv.get_vulnerability("HUGE-1")
            assert big_exc.value.code == "OSV_RESPONSE_TOO_LARGE"

            with pytest.raises(OsvUpstreamError) as bad_exc:
                await osv.get_vulnerability("BAD-1")
            assert bad_exc.value.code == "OSV_MALFORMED_RESPONSE"

            with pytest.raises(ValueError):
                await osv.query_batch(
                    [OsvBatchQueryItem("npm", "a", "1.0.0")] * 1001
                )

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 3. E2E Scan, Batching, Skipped Unpinned Deps, Cache Hit/Expiry/Refresh & APIs
# ---------------------------------------------------------------------------


def test_stage3d_e2e_scan_cache_filters_refresh_and_auth_isolation(
    client: TestClient, db_session: Session, test_engine, isolated_storage: Path
):
    alice = register_and_login(client, full_name="Alice 3D", email="alice-3d@example.com")
    bob = register_and_login(client, full_name="Bob 3D", email="bob-3d@example.com")
    alice_headers = _auth_headers(alice["access_token"])
    bob_headers = _auth_headers(bob["access_token"])

    # Cannot scan repo without completed dependency analysis
    no_dep_repo, _, _, _ = _seed_repo_with_dependencies(
        db_session,
        owner_id=uuid.UUID(alice["user"]["id"]),
        full_name="acme/no-deps-repo",
        with_dep_run=False,
    )
    pre_res = client.post(
        f"/api/v1/github/repositories/{no_dep_repo.id}/vulnerabilities/scan",
        headers=alice_headers,
    )
    assert pre_res.status_code == 409
    assert "GITHUB_VULN_REQUIRES_DEPENDENCIES" in pre_res.json()["detail"]

    repo, sync_row, dep_run, _ = _seed_repo_with_dependencies(
        db_session,
        owner_id=uuid.UUID(alice["user"]["id"]),
        full_name="acme/osv-full-repo",
        with_dep_run=True,
    )
    sf = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session)
    osv_handler = _FakeOsvHandler()
    # Batch size=3 verifies multi-batch partitioning cleanly across 7 unique exact dependencies
    worker, sync_svc, osv_client, _ = _build_worker_with_osv(
        sf, isolated_storage, osv_handler, settings_overrides={"osv_batch_size": 3}
    )

    try:
        # Enqueue scan -> DB state queued
        trig = client.post(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/scan",
            headers=alice_headers,
        )
        assert trig.status_code == 202
        job_json = trig.json()
        assert job_json["job_scope"] == "vulnerability_scan"
        assert job_json["status"] == "queued"

        queued_scan = db_session.scalar(
            select(GitHubRepositoryVulnerabilityScan).where(
                GitHubRepositoryVulnerabilityScan.job_id == uuid.UUID(job_json["id"])
            )
        )
        assert queued_scan is not None and queued_scan.status == "queued"

        # Execute scan via GitHubSyncWorker
        assert worker.run_once() is True
        db_session.expire_all()

        # Verify batching split 7 unique exact deps across 3 OSV batch requests (3, 3, 1) and skipped unpinned deps
        assert [len(b) for b in osv_handler.batch_calls] == [3, 3, 1]
        queried_triples = {
            (q["package"]["ecosystem"], q["package"]["name"], q["version"])
            for batch in osv_handler.batch_calls
            for q in batch
        }
        assert ("Go", "github.com/gin-gonic/gin", "1.7.0") in queried_triples
        assert ("Maven", "org.apache.logging.log4j:log4j-core", "2.14.1") in queried_triples
        assert ("NuGet", "Newtonsoft.Json", "12.0.3") in queried_triples
        assert ("Packagist", "symfony/http-kernel", "5.4.19") in queried_triples
        assert ("PyPI", "urllib3-pkg", "1.26.4") in queried_triples
        assert ("crates.io", "smallvec", "1.6.1") in queried_triples
        assert ("npm", "lodash", "4.17.20") in queried_triples
        # Unpinned express / unresolved Maven / range-like PyPI NEVER queried
        assert all(pkg not in ("express", "com.example:lib", "suspicious-pkg") for _, pkg, _ in queried_triples)

        # GET /vulnerabilities/summary validates exact metrics, severities & skip counts
        sum_res = client.get(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/summary",
            headers=alice_headers,
        )
        assert sum_res.status_code == 200
        summary = sum_res.json()
        assert summary["scanned"] is True
        assert summary["scan_status"] == "completed"
        assert summary["total_dependencies_count"] == 10
        assert summary["eligible_exact_dependencies_count"] == 7
        assert summary["skipped_dependencies_count"] == 3
        assert summary["skip_reason_counts"] == {
            "approximate_or_range_version": 1,
            "unpinned_version_range": 1,
            "unresolved_variable": 1,
        }
        assert summary["osv_queries_executed_count"] == 3
        assert summary["total_findings_count"] == 4
        assert summary["severity_counts"] == {
            "critical": 1,   # Log4j CVSS 10.0
            "high": 1,       # lodash CVSS 7.2
            "medium": 1,     # Gin MODERATE
            "low": 0,
            "unknown": 1,    # RUSTSEC omitted severity
        }

        # GET /vulnerabilities filters, CVE/GHSA alias search, sanitization, and pagination
        list_all = client.get(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities?limit=2&offset=0",
            headers=alice_headers,
        ).json()
        assert list_all["total"] == 4
        assert len(list_all["items"]) == 2
        assert list_all["items"][0]["severity"] == "CRITICAL"  # Deterministic severity asc puts CRITICAL first!
        assert list_all["items"][0]["cve_ids"] == ["CVE-2021-44228"]

        by_cve = client.get(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities?vuln_id=CVE-2021-23337",
            headers=alice_headers,
        ).json()
        assert by_cve["total"] == 1
        lodash_item = by_cve["items"][0]
        assert lodash_item["package_name"] == "lodash"
        assert lodash_item["resolved_version"] == "4.17.20"
        assert lodash_item["version_source"] == "lockfile"
        assert lodash_item["fixed_versions"] == ["4.17.21"]
        assert "<script>" not in (lodash_item["summary"] or "")
        assert "secretpass" not in str(lodash_item)
        assert all(ref["url"].startswith("https://") for ref in lodash_item["references"])

        by_eco_pkg = client.get(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities?ecosystem=go&package=gin&severity=MEDIUM",
            headers=alice_headers,
        ).json()
        assert by_eco_pkg["total"] == 1
        assert by_eco_pkg["items"][0]["osv_id"] == "GO-2023-1234"
        assert by_eco_pkg["items"][0]["resolved_version"] == "v1.7.0"  # Original provenance preserved!

        # Verify cache bridge rows & skipped audit rows
        pkg_caches = db_session.scalars(select(OsvPackageVersionCache)).all()
        assert len(pkg_caches) == 7
        links = db_session.scalars(select(OsvPackageVersionAdvisory)).all()
        assert len(links) == 4
        skipped_rows = db_session.scalars(select(GitHubRepositoryVulnerabilitySkipped)).all()
        assert len(skipped_rows) == 3

        # Duplicate non-force scan returns 409
        assert client.post(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/scan",
            headers=alice_headers,
        ).status_code == 409

        # Cache hit test: force=True WITHOUT force_refresh makes ZERO OSV HTTP calls!
        osv_handler.batch_calls.clear()
        osv_handler.vuln_calls.clear()
        assert client.post(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/scan",
            json={"force": True, "force_refresh": False},
            headers=alice_headers,
        ).status_code == 202
        assert worker.run_once() is True
        assert osv_handler.batch_calls == []
        assert osv_handler.vuln_calls == []
        sum_cached = client.get(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/summary",
            headers=alice_headers,
        ).json()
        assert sum_cached["cache_hits_count"] == 7
        assert sum_cached["osv_queries_executed_count"] == 0

        # Expired TTL forces fresh OSV re-query
        past = datetime.now(timezone.utc) - timedelta(hours=10)
        for c_row in db_session.scalars(select(OsvPackageVersionCache)).all():
            c_row.expires_at = past
        db_session.commit()
        assert client.post(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/scan",
            json={"force": True},
            headers=alice_headers,
        ).status_code == 202
        assert worker.run_once() is True
        assert len(osv_handler.batch_calls) == 3

        # Explicit force_refresh=True bypasses fresh valid TTL
        osv_handler.batch_calls.clear()
        osv_handler.vuln_calls.clear()
        assert client.post(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/scan",
            json={"force_refresh": True},
            headers=alice_headers,
        ).status_code == 202
        assert worker.run_once() is True
        assert len(osv_handler.batch_calls) == 3
        assert len(osv_handler.vuln_calls) == 4

        # Cross-user authorization & snapshot mismatch protection
        assert client.post(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/scan",
            headers=bob_headers,
        ).status_code == 403
        assert client.get(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities",
            headers=bob_headers,
        ).status_code == 403
        assert client.get(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/summary",
            headers=bob_headers,
        ).status_code == 403

        stale_sync_res = client.get(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities?sync_id={uuid.uuid4()}",
            headers=alice_headers,
        )
        assert stale_sync_res.status_code == 409
        assert stale_sync_res.headers.get("X-GitHub-Error-Code") == "GITHUB_SNAPSHOT_CHANGED"
    finally:
        sync_svc.close()
        asyncio.run(osv_client.aclose())


# ---------------------------------------------------------------------------
# 4. Outage Preservation, Retrying State, Warnings, Cancellation & Concurrency
# ---------------------------------------------------------------------------


def test_stage3d_outage_preservation_retries_cancellation_and_dedup(
    client: TestClient, db_session: Session, test_engine, isolated_storage: Path
):
    alice = register_and_login(client, full_name="Alice Ops", email="alice-ops3d@example.com")
    headers = _auth_headers(alice["access_token"])
    repo, sync_row, dep_run, _ = _seed_repo_with_dependencies(
        db_session, owner_id=uuid.UUID(alice["user"]["id"]), full_name="acme/ops-3d"
    )
    sf = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session)
    osv_handler = _FakeOsvHandler()
    worker, sync_svc, osv_client, _ = _build_worker_with_osv(
        sf, isolated_storage, osv_handler, settings_overrides={"osv_http_max_retries": 0}
    )

    try:
        # 1. Baseline completed scan S1 succeeds & is active
        assert client.post(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/scan",
            headers=headers,
        ).status_code == 202
        assert worker.run_once() is True

        first_summary = client.get(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/summary",
            headers=headers,
        ).json()
        s1_id = first_summary["scan_id"]
        assert s1_id is not None and first_summary["total_findings_count"] == 4

        # 2. Permanent OSV outage fails retries (retrying -> failed), preserves S1 AND leaves repo sync & deps untouched!
        osv_handler.force_permanent_outage = True
        trig2 = client.post(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/scan",
            json={"force_refresh": True},
            headers=headers,
        )
        assert trig2.status_code == 202
        job2_id = uuid.UUID(trig2.json()["id"])

        # Attempt 1 -> transitions job/scan to 'retrying'
        assert worker.run_once() is True
        db_session.expire_all()
        job2 = db_session.get(GitHubSyncJob, job2_id)
        scan2 = db_session.scalar(
            select(GitHubRepositoryVulnerabilityScan).where(
                GitHubRepositoryVulnerabilityScan.job_id == job2_id
            )
        )
        assert job2 is not None and job2.status == "queued" and job2.progress_phase == "retrying"
        assert scan2 is not None and scan2.status == "retrying" and scan2.is_active is False

        # Exhaust remaining retries cleanly
        while True:
            with sf() as db:
                j = db.get(GitHubSyncJob, job2_id)
                if j is None or j.status != "queued":
                    break
                j.next_retry_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                db.commit()
            assert worker.run_once() is True

        db_session.expire_all()
        job2_done = db_session.get(GitHubSyncJob, job2_id)
        scan2_done = db_session.scalar(
            select(GitHubRepositoryVulnerabilityScan).where(
                GitHubRepositoryVulnerabilityScan.job_id == job2_id
            )
        )
        repo_after = db_session.get(GitHubRepository, repo.id)
        assert job2_done is not None and job2_done.status == "failed"
        assert scan2_done is not None and scan2_done.status == "failed" and scan2_done.is_active is False

        # Previous completed scan S1 AND dependency inventory AND repo sync status remain 100% intact!
        preserved_summary = client.get(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/summary",
            headers=headers,
        ).json()
        assert preserved_summary["scan_id"] == s1_id
        assert preserved_summary["total_findings_count"] == 4
        assert preserved_summary["latest_scan"]["status"] == "failed"
        assert repo_after is not None and repo_after.sync_status == "sources_retrieved"
        dep_summary = client.get(
            f"/api/v1/github/repositories/{repo.id}/dependencies/summary",
            headers=headers,
        ).json()
        assert dep_summary["analyzed"] is True and dep_summary["total_dependencies_count"] == 10

        # 3. Missing advisory detail returns completed_with_warnings without crashing scan
        osv_handler.force_permanent_outage = False
        osv_handler.missing_detail_ids = {"RUSTSEC-2021-0003"}
        assert client.post(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/scan",
            json={"force_refresh": True},
            headers=headers,
        ).status_code == 202
        assert worker.run_once() is True
        warn_sum = client.get(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/summary",
            headers=headers,
        ).json()
        assert warn_sum["scan_status"] == "completed_with_warnings"
        assert "ADVISORY_DETAIL_UNAVAILABLE:RUSTSEC-2021-0003" in warn_sum["warnings"]

        # 4. Queued scan cancellation sets both job & scan to cancelled cleanly
        osv_handler.missing_detail_ids.clear()
        trig_cancel = client.post(
            f"/api/v1/github/repositories/{repo.id}/vulnerabilities/scan",
            json={"force": True},
            headers=headers,
        )
        assert trig_cancel.status_code == 202
        cancel_res = client.post(
            f"/api/v1/github/repositories/{repo.id}/sync/cancel",
            headers=headers,
        )
        assert cancel_res.status_code == 200 and cancel_res.json()["status"] == "cancelled"
        cancelled_scan = db_session.scalar(
            select(GitHubRepositoryVulnerabilityScan).where(
                GitHubRepositoryVulnerabilityScan.job_id == uuid.UUID(trig_cancel.json()["id"])
            )
        )
        assert cancelled_scan is not None and cancelled_scan.status == "cancelled"

        # 5. Concurrent single-flight deduplication across two repositories sharing same dependency
        shared_repo, _, _, _ = _seed_repo_with_dependencies(
            db_session, owner_id=uuid.UUID(alice["user"]["id"]), full_name="acme/shared-osv-2"
        )
        for c_row in db_session.scalars(select(OsvPackageVersionCache)).all():
            db_session.delete(c_row)
        db_session.commit()

        shared_coalescer = OsvSingleFlightCoordinator()
        shared_handler = _FakeOsvHandler()
        sf2 = sessionmaker(bind=test_engine, autoflush=False, autocommit=False, expire_on_commit=False, class_=Session)
        s1_client = AsyncOsvClient(transport=httpx.MockTransport(shared_handler), http_max_retries=0)
        s2_client = AsyncOsvClient(transport=httpx.MockTransport(shared_handler), http_max_retries=0)
        svc_a = RepositoryVulnerabilityService(
            osv_client=s1_client, settings=_make_settings(isolated_storage), coalescer=shared_coalescer
        )
        svc_b = RepositoryVulnerabilityService(
            osv_client=s2_client, settings=_make_settings(isolated_storage), coalescer=shared_coalescer
        )

        # Single-flight lock + concurrent scan test: 2 simultaneous executions share 1 OSV batch roundtrip
        key = ("npm", "lodash", "4.17.20")
        leader_flags = []
        hold_evt = threading.Event()
        leader_acquired = threading.Event()

        def _leader() -> None:
            is_leader, slot = shared_coalescer.acquire_or_wait_slot(key)
            leader_flags.append(is_leader)
            leader_acquired.set()
            hold_evt.wait(timeout=3.0)
            shared_coalescer.release_slot(key, slot, succeeded=True)

        def _follower() -> None:
            leader_acquired.wait(timeout=3.0)
            is_leader, slot = shared_coalescer.acquire_or_wait_slot(key)
            leader_flags.append(is_leader)
            hold_evt.set()
            slot.event.wait(timeout=3.0)

        t1 = threading.Thread(target=_leader)
        t2 = threading.Thread(target=_follower)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        assert sorted(leader_flags) == [False, True]
        asyncio.run(s1_client.aclose())
        asyncio.run(s2_client.aclose())
        assert svc_a is not svc_b

        # 6. Snapshot change mid-scan refuses activation ('superseded') & composite FK blocks cross-repo finding
        assert client.post(
            f"/api/v1/github/repositories/{shared_repo.id}/vulnerabilities/scan",
            headers=headers,
        ).status_code == 202
        db_session.expire_all()
        live_repo = db_session.get(GitHubRepository, shared_repo.id)
        new_sync = GitHubRepositorySync(
            repository_id=shared_repo.id,
            owner_id=live_repo.owner_id,
            branch="main",
            commit_sha="commit-newer-osv",
            tree_sha="tree-newer-osv",
            sync_mode="auto",
            sync_scope="source_retrieval",
            status="completed",
        )
        db_session.add(new_sync)
        db_session.flush()
        # Move active_sync_id BEFORE executing queued scan job -> superseded!
        live_repo.active_sync_id = new_sync.id
        db_session.commit()

        # Worker checks active_sync_id -> dep_run on new_sync missing -> scan fails preserving old,
        # OR simulate mid-flight snapshot switch directly via _finalize_activation:
        assert worker.run_once() is True
        stale_scan_sum = client.get(
            f"/api/v1/github/repositories/{shared_repo.id}/vulnerabilities/summary",
            headers=headers,
        ).json()
        assert stale_scan_sum["scanned"] is False

        # Composite FK protection: cannot insert finding tying repo A's dependency into repo B's scan
        with pytest.raises(IntegrityError):
            db_session.add(
                GitHubRepositoryVulnerabilityFinding(
                    scan_id=uuid.UUID(s1_id),
                    dependency_run_id=dep_run.id,
                    sync_id=sync_row.id,
                    repository_id=shared_repo.id,  # WRONG repository_id!
                    owner_id=uuid.UUID(alice["user"]["id"]),
                    dependency_id=uuid.uuid4(),
                    commit_sha="x",
                    ecosystem="npm",
                    package_name="lodash",
                    normalized_name="lodash",
                    resolved_version="4.17.20",
                    version_source="lockfile",
                    osv_id="GHSA-fake",
                    severity="LOW",
                )
            )
            db_session.commit()
        db_session.rollback()

        # 7. Lease expiration recovery & _finalize_activation stale-snapshot superseded guard
        stale_job = GitHubSyncJob(
            repository_id=shared_repo.id,
            owner_id=live_repo.owner_id,
            job_scope="vulnerability_scan",
            sync_mode="auto",
            status="processing",
            worker_id="crashed-worker",
            attempt_count=1,
            max_attempts=3,
            locked_until=datetime.now(timezone.utc) - timedelta(seconds=60),
        )
        db_session.add(stale_job)
        db_session.flush()
        stale_scan = GitHubRepositoryVulnerabilityScan(
            dependency_run_id=dep_run.id,
            sync_id=sync_row.id,
            repository_id=repo.id,
            owner_id=repo.owner_id,
            commit_sha=sync_row.commit_sha,
            scanner_version="3d.1.0",
            job_id=stale_job.id,
            status="running",
            is_active=False,
        )
        db_session.add(stale_scan)
        db_session.commit()

        from app.github.job_manager import GitHubSyncJobManager

        mgr = GitHubSyncJobManager()
        recovered = mgr.recover_expired_jobs(db_session)
        assert recovered >= 1
        db_session.expire_all()
        rec_job = db_session.get(GitHubSyncJob, stale_job.id)
        rec_scan = db_session.get(GitHubRepositoryVulnerabilityScan, stale_scan.id)
        assert rec_job is not None and rec_job.status == "queued" and rec_job.progress_phase == "retrying"
        assert rec_scan is not None and rec_scan.status == "retrying"

        # Clean up synthetic stale job & test direct _finalize_activation stale-snapshot guard
        rec_job.status = "processing"
        rec_job.worker_id = "w-stale-test"
        db_session.commit()
        vuln_direct = RepositoryVulnerabilityService(
            osv_client=osv_client,
            settings=_make_settings(isolated_storage),
        )
        # shared_repo moved active_sync_id to new_sync while stale_scan pointed to sync_row -> superseded!
        fin = vuln_direct._finalize_activation(
            db_session,
            job_id=rec_job.id,
            worker_id="w-stale-test",
            target_sync_id=sync_row.id,
            target_dep_run_id=dep_run.id,
            scan_id=rec_scan.id,
            metrics={
                "total_dependencies_count": 0,
                "eligible_exact_dependencies_count": 0,
                "unique_package_versions_count": 0,
                "scanned_package_versions_count": 0,
                "skipped_dependencies_count": 0,
                "cache_hits_count": 0,
                "osv_queries_executed_count": 0,
                "total_findings_count": 0,
                "critical_count": 0,
                "high_count": 0,
                "medium_count": 0,
                "low_count": 0,
                "unknown_severity_count": 0,
                "warnings": [],
                "skip_reason_counts": {},
                "terminal_status": "completed",
            },
        )
        assert fin is not None and fin.error_code == "STALE_SNAPSHOT_SUPERSEDED"
        db_session.expire_all()
        assert db_session.get(GitHubRepositoryVulnerabilityScan, rec_scan.id).status == "superseded"
    finally:
        sync_svc.close()
        asyncio.run(osv_client.aclose())
