"""Comprehensive deterministic & adversarial unit tests for Stage 3B dependency parsers."""

from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path

import pytest

from app.github.dependencies import (
    DEPENDENCY_ANALYZER_VERSION,
    ECOSYSTEM_CARGO,
    ECOSYSTEM_COMPOSER,
    ECOSYSTEM_GO,
    ECOSYSTEM_MAVEN,
    ECOSYSTEM_NPM,
    ECOSYSTEM_NUGET,
    ECOSYSTEM_PYPI,
    VerifiedArtifactInput,
    parse_repository_dependencies,
)
from app.services.storage_service import LocalStorageBackend


def _art(path: str, text: str, *, file_id: uuid.UUID | None = None) -> VerifiedArtifactInput:
    raw = text.encode("utf-8")
    return VerifiedArtifactInput(
        path=path,
        file_id=file_id or uuid.uuid4(),
        retrieval_status="retrieved",
        redaction_status="clean",
        sanitized_sha256=hashlib.sha256(raw).hexdigest(),
        sanitized_size_bytes=len(raw),
        raw_bytes=raw,
    )


def test_npm_lockfile_v1_v2_v3_scoped_direct_transitive_and_conflicts():
    pkg_json = json.dumps(
        {
            "name": "web-app",
            "dependencies": {
                "express": "^4.21.0",
                "@babel/core": "7.24.0",
            },
            "devDependencies": {
                "vitest": "~2.0.0",
                "express": "^4.19.0",  # conflicting & duplicate across sections -> runtime wins with warning
            },
            "optionalDependencies": {
                "fsevents": "^2.3.3",
                "custom-git": "git+https://user:passToken@github.com/org/private.git",
            },
        }
    )

    # Lockfile v3
    lock_v3 = json.dumps(
        {
            "name": "web-app",
            "lockfileVersion": 3,
            "packages": {
                "": {
                    "dependencies": {"express": "^4.21.0", "@babel/core": "7.24.0"},
                    "devDependencies": {"vitest": "~2.0.0"},
                },
                "node_modules/@babel/core": {
                    "version": "7.24.0",
                    "dependencies": {"@babel/parser": "^7.24.0"},
                },
                "node_modules/@babel/parser": {
                    "version": "7.24.4",
                },
                "node_modules/express": {
                    "version": "4.21.2",
                    "dependencies": {"accepts": "~1.3.8"},
                },
                "node_modules/accepts": {
                    "version": "1.3.8",
                },
                "node_modules/vitest": {
                    "version": "2.0.5",
                    "dev": True,
                },
            },
        }
    )

    res_v3 = parse_repository_dependencies([_art("frontend/package.json", pkg_json), _art("frontend/package-lock.json", lock_v3)])
    assert res_v3.analyzer_version == DEPENDENCY_ANALYZER_VERSION
    assert res_v3.ecosystems_detected == (ECOSYSTEM_NPM,)
    assert res_v3.has_lockfile_coverage is True

    by_name = {d.normalized_name: d for d in res_v3.dependencies}
    assert by_name["express"].resolved_version == "4.21.2"
    assert by_name["express"].dependency_depth == "direct"
    assert by_name["express"].dependency_scope == "runtime"
    assert by_name["express"].version_source == "lockfile"
    assert by_name["@babel/core"].dependency_depth == "direct"
    assert by_name["@babel/parser"].dependency_depth == "transitive"
    assert by_name["accepts"].dependency_depth == "transitive"
    assert by_name["vitest"].dependency_scope == "dev"
    # fsevents declared range only, absent from lockfile; custom-git URL has unavailable version and redacted credentials
    assert by_name["fsevents"].resolved_version is None
    assert by_name["fsevents"].version_source == "manifest_range_only"
    assert by_name["custom-git"].resolved_version is None
    assert by_name["custom-git"].version_source == "unavailable"
    assert "passToken" not in (by_name["custom-git"].declared_requirement or "")

    edge_pairs = {(e.parent_key, e.child_key) for e in res_v3.edges}
    assert (by_name["express"].dependency_key, by_name["accepts"].dependency_key) in edge_pairs
    assert (by_name["@babel/core"].dependency_key, by_name["@babel/parser"].dependency_key) in edge_pairs
    assert any("Conflicting declarations" in w for w in res_v3.warnings)

    # Lockfile v2 (identical packages shape + legacy dependencies)
    lock_v2 = json.loads(lock_v3)
    lock_v2["lockfileVersion"] = 2
    res_v2 = parse_repository_dependencies([_art("package.json", pkg_json), _art("package-lock.json", json.dumps(lock_v2))])
    assert any(d.normalized_name == "accepts" and d.dependency_depth == "transitive" for d in res_v2.dependencies)

    # Lockfile v1 (`dependencies` nested tree)
    lock_v1 = json.dumps(
        {
            "name": "web-app",
            "lockfileVersion": 1,
            "dependencies": {
                "@babel/core": {
                    "version": "7.24.0",
                    "requires": {"@babel/parser": "^7.24.0"},
                    "dependencies": {
                        "@babel/parser": {"version": "7.24.1"}
                    },
                },
                "express": {
                    "version": "4.21.1",
                    "requires": {"accepts": "~1.3.8"},
                },
                "accepts": {
                    "version": "1.3.8",
                },
                "vitest": {
                    "version": "2.0.5",
                    "dev": True,
                },
            },
        }
    )
    res_v1 = parse_repository_dependencies([_art("package.json", pkg_json), _art("package-lock.json", lock_v1)])
    v1_by_name = {d.normalized_name: d for d in res_v1.dependencies}
    assert v1_by_name["express"].dependency_depth == "direct"
    assert v1_by_name["accepts"].dependency_depth == "transitive"
    assert v1_by_name["@babel/parser"].resolved_version == "7.24.1"
    v1_edges = {(e.parent_key, e.child_key) for e in res_v1.edges}
    assert (v1_by_name["@babel/core"].dependency_key, v1_by_name["@babel/parser"].dependency_key) in v1_edges
    assert (v1_by_name["express"].dependency_key, v1_by_name["accepts"].dependency_key) in v1_edges

    # Manifest-only keeps range constraints unguessed
    res_manifest_only = parse_repository_dependencies([_art("package.json", pkg_json)])
    mo_by_name = {d.normalized_name: d for d in res_manifest_only.dependencies}
    assert mo_by_name["express"].resolved_version is None
    assert mo_by_name["express"].version_source == "manifest_range_only"
    assert mo_by_name["@babel/core"].resolved_version == "7.24.0"
    assert mo_by_name["@babel/core"].version_source == "pinned_manifest"
    assert "DIRECT_ONLY_NO_LOCKFILE" in res_manifest_only.partial_reasons


def test_python_requirements_pyproject_and_poetry_lock():
    reqs = "\n".join(
        [
            "# Comment",
            "Flask_Admin==1.6.1",
            "fastapi>=0.115.0,<1.0.0 ; python_version >= '3.11'",
            "private-lib @ https://deploy_user:superSecretToken99@git.example.com/org/lib.git",
            "-r requirements-base.txt",
        ]
    )
    reqs_dev = "pytest==8.3.4\n"

    pyproject = """
[tool.poetry]
name = "svc"
version = "0.1.0"

[tool.poetry.dependencies]
python = "^3.12"
httpx = "^0.27.0"
pydantic = "==2.10.3"

[tool.poetry.group.dev.dependencies]
ruff = "^0.8.0"
"""
    poetry_lock = """
[[package]]
name = "httpx"
version = "0.27.2"
groups = ["main"]

[package.dependencies]
anyio = ">=3.0"

[[package]]
name = "anyio"
version = "4.7.0"
groups = ["main"]

[[package]]
name = "pydantic"
version = "2.10.3"
groups = ["main"]

[[package]]
name = "ruff"
version = "0.8.4"
groups = ["dev"]
"""

    res_reqs = parse_repository_dependencies([_art("requirements.txt", reqs), _art("requirements-dev.txt", reqs_dev)])
    r_by_name = {d.normalized_name: d for d in res_reqs.dependencies}
    assert r_by_name["flask-admin"].resolved_version == "1.6.1"
    assert r_by_name["flask-admin"].version_source == "pinned_manifest"
    assert r_by_name["fastapi"].resolved_version is None
    assert r_by_name["fastapi"].version_source == "manifest_range_only"
    assert r_by_name["private-lib"].version_source == "unavailable"
    assert "superSecretToken99" not in (r_by_name["private-lib"].declared_requirement or "")
    assert r_by_name["pytest"].dependency_scope == "dev"
    assert any("include directive" in w for w in res_reqs.warnings)

    res_poetry = parse_repository_dependencies([_art("pyproject.toml", pyproject), _art("poetry.lock", poetry_lock)])
    p_by_name = {d.normalized_name: d for d in res_poetry.dependencies}
    assert res_poetry.ecosystems_detected == (ECOSYSTEM_PYPI,)
    assert p_by_name["httpx"].dependency_depth == "direct"
    assert p_by_name["httpx"].resolved_version == "0.27.2"
    assert p_by_name["anyio"].dependency_depth == "transitive"
    assert p_by_name["ruff"].dependency_scope == "dev"
    assert p_by_name["ruff"].dependency_depth == "direct"
    assert {(e.parent_key, e.child_key) for e in res_poetry.edges} == {
        (p_by_name["httpx"].dependency_key, p_by_name["anyio"].dependency_key)
    }


def test_rust_php_and_go_parsers():
    cargo_toml = """
[package]
name = "raiha-worker"
version = "0.1.0"

[dependencies]
serde = "1.0"

[dev-dependencies]
criterion = "=0.5.1"

[build-dependencies]
cc = "1.1"
"""
    cargo_lock = """
version = 3

[[package]]
name = "raiha-worker"
version = "0.1.0"
dependencies = ["serde"]

[[package]]
name = "serde"
version = "1.0.215"
source = "registry+https://github.com/rust-lang/crates.io-index"
dependencies = ["serde_derive 1.0.215"]

[[package]]
name = "serde_derive"
version = "1.0.215"
source = "registry+https://github.com/rust-lang/crates.io-index"

[[package]]
name = "criterion"
version = "0.5.1"
source = "registry+https://github.com/rust-lang/crates.io-index"

[[package]]
name = "cc"
version = "1.1.30"
source = "registry+https://github.com/rust-lang/crates.io-index"
"""
    rust_res = parse_repository_dependencies([_art("Cargo.toml", cargo_toml), _art("Cargo.lock", cargo_lock)])
    rust_map = {d.normalized_name: d for d in rust_res.dependencies}
    assert "raiha-worker" not in rust_map
    assert rust_map["serde"].dependency_depth == "direct"
    assert rust_map["serde"].dependency_scope == "runtime"
    assert rust_map["serde_derive"].dependency_depth == "transitive"
    assert rust_map["criterion"].dependency_scope == "dev"
    assert rust_map["cc"].dependency_scope == "build"
    assert (rust_map["serde"].dependency_key, rust_map["serde_derive"].dependency_key) in {
        (e.parent_key, e.child_key) for e in rust_res.edges
    }

    composer_json = json.dumps(
        {
            "require": {"php": "^8.2", "ext-json": "*", "laravel/framework": "^11.0"},
            "require-dev": {"phpunit/phpunit": "11.2.0"},
        }
    )
    composer_lock = json.dumps(
        {
            "packages": [
                {"name": "laravel/framework", "version": "v11.31.0", "require": {"symfony/http-kernel": "^7.0", "ext-mbstring": "*"}},
                {"name": "symfony/http-kernel", "version": "v7.1.8"},
            ],
            "packages-dev": [
                {"name": "phpunit/phpunit", "version": "11.2.0"},
            ],
        }
    )
    php_res = parse_repository_dependencies([_art("composer.json", composer_json), _art("composer.lock", composer_lock)])
    php_map = {d.normalized_name: d for d in php_res.dependencies}
    assert "php" not in php_map and "ext-json" not in php_map
    assert php_map["laravel/framework"].dependency_depth == "direct"
    assert php_map["symfony/http-kernel"].dependency_depth == "transitive"
    assert php_map["phpunit/phpunit"].dependency_scope == "dev"
    assert (php_map["laravel/framework"].dependency_key, php_map["symfony/http-kernel"].dependency_key) in {
        (e.parent_key, e.child_key) for e in php_res.edges
    }

    go_mod = """
module example.com/app

go 1.23

require (
    github.com/gin-gonic/gin v1.10.0
    golang.org/x/net v0.30.0 // indirect
)

replace golang.org/x/net => golang.org/x/net v0.31.0
"""
    go_sum = """
github.com/gin-gonic/gin v1.10.0 h1:abc=
github.com/gin-gonic/gin v1.10.0/go.mod h1:def=
golang.org/x/net v0.31.0 h1:ghi=
github.com/extra/pkg v0.2.0 h1:jkl=
"""
    go_res = parse_repository_dependencies([_art("go.mod", go_mod), _art("go.sum", go_sum)])
    go_map = {d.normalized_name: d for d in go_res.dependencies}
    assert go_res.ecosystems_detected == (ECOSYSTEM_GO,)
    assert go_map["github.com/gin-gonic/gin"].dependency_depth == "direct"
    assert go_map["github.com/gin-gonic/gin"].version_source == "lockfile"
    assert go_map["golang.org/x/net"].dependency_depth == "transitive"
    assert go_map["golang.org/x/net"].resolved_version == "v0.31.0"
    assert go_map["github.com/extra/pkg"].dependency_depth == "unknown"
    assert go_res.edges == ()  # go.sum must NEVER invent edges


def test_tier2_java_and_dotnet_parsers_preserve_unresolved_versions():
    pom_xml = """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <dependencies>
    <dependency>
      <groupId>org.springframework.boot</groupId>
      <artifactId>spring-boot-starter-web</artifactId>
    </dependency>
    <dependency>
      <groupId>com.fasterxml.jackson.core</groupId>
      <artifactId>jackson-databind</artifactId>
      <version>${jackson.version}</version>
    </dependency>
    <dependency>
      <groupId>org.junit.jupiter</groupId>
      <artifactId>junit-jupiter</artifactId>
      <version>5.11.0</version>
      <scope>test</scope>
    </dependency>
  </dependencies>
</project>
"""
    pom_res = parse_repository_dependencies([_art("backend/pom.xml", pom_xml)])
    pom_map = {d.normalized_name: d for d in pom_res.dependencies}
    assert pom_res.ecosystems_detected == (ECOSYSTEM_MAVEN,)
    assert pom_map["org.springframework.boot:spring-boot-starter-web"].resolved_version is None
    assert pom_map["org.springframework.boot:spring-boot-starter-web"].version_source == "unavailable"
    assert pom_map["com.fasterxml.jackson.core:jackson-databind"].resolved_version is None
    assert pom_map["com.fasterxml.jackson.core:jackson-databind"].version_source == "unresolved_variable"
    assert pom_map["org.junit.jupiter:junit-jupiter"].resolved_version == "5.11.0"
    assert pom_map["org.junit.jupiter:junit-jupiter"].dependency_scope == "test"

    gradle_kts = """
dependencies {
    implementation("org.slf4j:slf4j-api:2.0.+")
    implementation("com.google.guava:guava:$guavaVersion")
    testImplementation("junit:junit:4.13.2")
}
"""
    gradle_lock = """
# Gradle lockfile
org.slf4j:slf4j-api:2.0.16=compileClasspath,runtimeClasspath
empty=
"""
    gradle_res = parse_repository_dependencies(
        [_art("svc/build.gradle.kts", gradle_kts), _art("svc/gradle.lockfile", gradle_lock)]
    )
    gr_map = {d.normalized_name: d for d in gradle_res.dependencies}
    assert gr_map["org.slf4j:slf4j-api"].resolved_version == "2.0.16"
    assert gr_map["org.slf4j:slf4j-api"].version_source == "lockfile"
    assert gr_map["com.google.guava:guava"].resolved_version is None
    assert gr_map["com.google.guava:guava"].version_source == "unresolved_variable"
    assert gr_map["junit:junit"].resolved_version == "4.13.2"
    assert gr_map["junit:junit"].dependency_scope == "test"

    csproj = """<Project Sdk="Microsoft.NET.Sdk.Web">
  <ItemGroup>
    <PackageReference Include="Newtonsoft.Json" Version="13.0.3" />
    <PackageReference Include="Serilog" Version="$(SerilogVersion)" />
    <PackageReference Include="Roslynator.Analyzers" Version="4.12.0">
      <PrivateAssets>all</PrivateAssets>
    </PackageReference>
  </ItemGroup>
</Project>
"""
    nuget_lock = json.dumps(
        {
            "version": 1,
            "dependencies": {
                "net8.0": {
                    "MyLocalLib": {"type": "Project"},
                    "Newtonsoft.Json": {"type": "Direct", "requested": "[13.0.3, )", "resolved": "13.0.3"},
                    "Serilog": {
                        "type": "Direct",
                        "resolved": "4.1.0",
                        "dependencies": {"Microsoft.Extensions.Logging": "8.0.0"},
                    },
                    "Microsoft.Extensions.Logging": {"type": "Transitive", "resolved": "8.0.1"},
                }
            },
        }
    )
    dotnet_res = parse_repository_dependencies(
        [_art("api/Api.csproj", csproj), _art("api/packages.lock.json", nuget_lock)]
    )
    dn_map = {d.normalized_name: d for d in dotnet_res.dependencies}
    assert dotnet_res.ecosystems_detected == (ECOSYSTEM_NUGET,)
    assert "mylocallib" not in dn_map
    assert dn_map["newtonsoft.json"].dependency_depth == "direct"
    assert dn_map["microsoft.extensions.logging"].dependency_depth == "transitive"
    assert dn_map["roslynator.analyzers"].dependency_scope == "build"
    assert (dn_map["serilog"].dependency_key, dn_map["microsoft.extensions.logging"].dependency_key) in {
        (e.parent_key, e.child_key) for e in dotnet_res.edges
    }


def test_adversarial_malformed_xxe_deep_json_oversize_empty_and_determinism(tmp_path: Path):
    # 1. XML entity expansion attempt rejected fail-closed
    xxe_pom = """<?xml version="1.0"?>
<!DOCTYPE lolz [
  <!ENTITY lol "lol">
  <!ENTITY lol2 "&lol;&lol;&lol;">
]>
<project><dependencies><dependency><groupId>a</groupId><artifactId>b</artifactId></dependency></dependencies></project>
"""
    xxe_res = parse_repository_dependencies([_art("pom.xml", xxe_pom)])
    assert xxe_res.dependencies == ()
    assert "UNSAFE_XML_DECLARATION" in xxe_res.partial_reasons

    # 2. Malformed JSON, TOML, XML reported via partial_reasons rather than silent empty success
    bad_res = parse_repository_dependencies(
        [
            _art("package.json", "{invalid-json"),
            _art("Cargo.toml", "broken = ["),
            _art("bad/pom.xml", "<project><broken></project>"),
        ]
    )
    assert "DEPENDENCY_MALFORMED_JSON" in bad_res.partial_reasons
    assert "DEPENDENCY_MALFORMED_TOML" in bad_res.partial_reasons
    assert "DEPENDENCY_MALFORMED_XML" in bad_res.partial_reasons

    # 3. Deeply nested JSON blocked before RecursionError
    deep_json = ('{"a":' * 75) + "{}" + ("}" * 75)
    deep_res = parse_repository_dependencies([_art("package.json", deep_json)])
    assert deep_res.dependencies == ()
    assert "DEPENDENCY_JSON_TOO_DEEP" in deep_res.partial_reasons

    # 4. Empty manifests & lockfiles
    empty_res = parse_repository_dependencies([_art("package.json", "   "), _art("package-lock.json", "")])
    assert empty_res.dependencies == ()
    assert "MANIFEST_EMPTY" in empty_res.partial_reasons
    assert "LOCKFILE_EMPTY" in empty_res.partial_reasons

    # 5. Oversized manifest rejected deterministically & unverified storage SHA-256 rejected
    huge_pkg = json.dumps({"dependencies": {"react": "19.0.0"}}) + (" " * 5000)
    oversize_res = parse_repository_dependencies([_art("package.json", huge_pkg)], max_manifest_bytes=1024)
    assert oversize_res.dependencies == ()
    assert "DEPENDENCY_FILE_OVERSIZE" in oversize_res.partial_reasons

    storage = LocalStorageBackend(tmp_path / "storage")
    payload = b'{"dependencies": {"axios": "^1.7.0"}}'
    key = storage.save_bytes_atomic("github_repos/u/r/pkg.txt", payload)
    corrupt_art = VerifiedArtifactInput(
        path="package.json",
        file_id=uuid.uuid4(),
        retrieval_status="retrieved",
        redaction_status="clean",
        sanitized_storage_key=key,
        sanitized_sha256="0" * 64,  # wrong hash!
        sanitized_size_bytes=len(payload),
    )
    corrupt_res = parse_repository_dependencies([corrupt_art], storage=storage)
    assert corrupt_res.dependencies == ()
    assert "MISSING_OR_CORRUPT_DEPENDENCY_FILE" in corrupt_res.partial_reasons

    # 6. Determinism across repeated runs & reversed input order
    a1 = _art("b/package.json", '{"dependencies":{"zod":"^3.23.0"}}')
    a2 = _art("a/requirements.txt", "uvicorn==0.34.0\nanyio>=4.0\n")
    r1 = parse_repository_dependencies([a1, a2])
    r2 = parse_repository_dependencies([a2, a1])
    assert r1 == r2
