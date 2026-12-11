"""Bounded, non-executing manifest and configuration parsers for Stage 2C."""

from __future__ import annotations

import json
import posixpath
import re
import tomllib
from typing import Any

from app.github.classifier.models import ManifestSignals
from app.github.classifier.rules import (
    COMPOSER_PACKAGE_FRAMEWORKS,
    COMPOSE_IMAGE_SERVICES,
    GO_MODULE_FRAMEWORKS,
    NPM_PACKAGE_BUILD_TOOLS,
    NPM_PACKAGE_FRAMEWORKS,
    PYTHON_PACKAGE_BUILD_TOOLS,
    PYTHON_PACKAGE_FRAMEWORKS,
    RUBY_GEM_FRAMEWORKS,
    RUST_CRATE_FRAMEWORKS,
)

_SAFE_PKG_NAME_RE = re.compile(r"^([A-Za-z0-9_.-]+)")
_XML_UNSAFE_DECL_RE = re.compile(r"<!\s*(?:doctype|entity)\b", re.IGNORECASE)
_XML_TAG_RE = re.compile(r"<([A-Za-z0-9_:-]+)>([^<]{1,200})</\1>")
_CSPROJ_SDK_RE = re.compile(r'<Project[^>]*\bSdk="([^"]{1,120})"', re.IGNORECASE)
_CSPROJ_PKG_RE = re.compile(r'<PackageReference[^>]*\bInclude="([^"]{1,160})"', re.IGNORECASE)
_GO_VERSION_RE = re.compile(r"^go\s+\d+\.\d+", re.MULTILINE)
_GO_REQUIRE_RE = re.compile(r"^\s*(?:require\s+)?([A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)+)\s+v")
_GEM_RE = re.compile(r"""^\s*gem\s+['"]([A-Za-z0-9_-]+)['"]""")
_WORKFLOW_USES_RE = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?([A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+)@")
_COMPOSE_IMAGE_RE = re.compile(r"^\s*image:\s*['\"]?([^\s'\"]+)")


def is_manifest_or_stack_file(path: str) -> bool:
    """Return True if sanitized file may carry curated technology stack signals."""
    lower = path.lower()
    name = posixpath.basename(lower)
    _, ext = posixpath.splitext(name)

    if name in (
        "package.json",
        "composer.json",
        "pyproject.toml",
        "cargo.toml",
        "go.mod",
        "gemfile",
        "pom.xml",
        "chart.yaml",
        "dockerfile",
        "containerfile",
    ):
        return True
    if name.startswith("tsconfig") and ext == ".json":
        return True
    if name.startswith("requirements") and ext == ".txt":
        return True
    if name.startswith(("dockerfile.", "docker-compose", "compose.")):
        return True
    if name.endswith(".dockerfile"):
        return True
    if ".github/workflows/" in lower and ext in (".yml", ".yaml"):
        return True
    if ext in (".csproj", ".tf", ".tfvars"):
        return True
    return False


def _normalize_python_pkg(spec: str) -> str | None:
    stripped = spec.strip()
    if not stripped or stripped.startswith(("#", "-")):
        return None
    # Strip URL-based installs completely so credentialed URLs are never inspected as names
    if "://" in stripped and "@" not in stripped.split("://", 1)[0]:
        return None
    if "@" in stripped:
        before_at = stripped.split("@", 1)[0].strip()
        if not before_at:
            return None
        stripped = before_at
    match = _SAFE_PKG_NAME_RE.match(stripped)
    if not match:
        return None
    return match.group(1).lower().replace("_", "-")


def _parse_package_json(text: str) -> ManifestSignals:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return ManifestSignals(partial_reason="MANIFEST_PARSE_SKIPPED")
    if not isinstance(data, dict):
        return ManifestSignals(partial_reason="MANIFEST_PARSE_SKIPPED")

    frameworks: set[str] = set()
    build_tools: set[str] = set()
    runtimes: set[str] = {"Node.js"}

    for section in ("dependencies", "devDependencies", "peerDependencies"):
        deps = data.get(section)
        if not isinstance(deps, dict):
            continue
        for pkg_name in deps:
            if not isinstance(pkg_name, str):
                continue
            key = pkg_name.strip().lower()
            if key in NPM_PACKAGE_FRAMEWORKS:
                frameworks.add(NPM_PACKAGE_FRAMEWORKS[key])
            if key in NPM_PACKAGE_BUILD_TOOLS:
                build_tools.add(NPM_PACKAGE_BUILD_TOOLS[key])

    pkg_mgr = data.get("packageManager")
    if isinstance(pkg_mgr, str):
        mgr_name = pkg_mgr.split("@", 1)[0].strip().lower()
        if mgr_name in ("npm", "pnpm", "yarn", "bun"):
            build_tools.add(mgr_name)
        if mgr_name == "bun":
            runtimes.add("Bun")

    if not any(t in build_tools for t in ("npm", "pnpm", "yarn", "bun")):
        build_tools.add("npm")

    return ManifestSignals(
        frameworks=tuple(sorted(frameworks)),
        runtimes=tuple(sorted(runtimes)),
        build_tools=tuple(sorted(build_tools)),
    )


def _parse_composer_json(text: str) -> ManifestSignals:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return ManifestSignals(partial_reason="MANIFEST_PARSE_SKIPPED")
    if not isinstance(data, dict):
        return ManifestSignals(partial_reason="MANIFEST_PARSE_SKIPPED")

    frameworks: set[str] = set()
    build_tools: set[str] = {"Composer"}
    runtimes: set[str] = {"PHP"}

    for section in ("require", "require-dev"):
        deps = data.get(section)
        if not isinstance(deps, dict):
            continue
        for pkg_name in deps:
            if not isinstance(pkg_name, str):
                continue
            key = pkg_name.strip().lower()
            if key in COMPOSER_PACKAGE_FRAMEWORKS:
                frameworks.add(COMPOSER_PACKAGE_FRAMEWORKS[key])
            elif key == "phpunit/phpunit":
                build_tools.add("PHPUnit")

    return ManifestSignals(
        frameworks=tuple(sorted(frameworks)),
        runtimes=tuple(sorted(runtimes)),
        build_tools=tuple(sorted(build_tools)),
    )


def _collect_python_pkg(pkg_norm: str, frameworks: set[str], build_tools: set[str]) -> None:
    if pkg_norm in PYTHON_PACKAGE_FRAMEWORKS:
        frameworks.add(PYTHON_PACKAGE_FRAMEWORKS[pkg_norm])
    if pkg_norm in PYTHON_PACKAGE_BUILD_TOOLS:
        build_tools.add(PYTHON_PACKAGE_BUILD_TOOLS[pkg_norm])


def _parse_pyproject_toml(text: str) -> ManifestSignals:
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return ManifestSignals(partial_reason="MANIFEST_PARSE_SKIPPED")
    if not isinstance(data, dict):
        return ManifestSignals(partial_reason="MANIFEST_PARSE_SKIPPED")

    frameworks: set[str] = set()
    build_tools: set[str] = set()
    runtimes: set[str] = {"Python"}

    project = data.get("project")
    if isinstance(project, dict):
        deps = project.get("dependencies")
        if isinstance(deps, list):
            for spec in deps:
                if isinstance(spec, str):
                    pkg = _normalize_python_pkg(spec)
                    if pkg:
                        _collect_python_pkg(pkg, frameworks, build_tools)
        opt_deps = project.get("optional-dependencies")
        if isinstance(opt_deps, dict):
            for group_list in opt_deps.values():
                if isinstance(group_list, list):
                    for spec in group_list:
                        if isinstance(spec, str):
                            pkg = _normalize_python_pkg(spec)
                            if pkg:
                                _collect_python_pkg(pkg, frameworks, build_tools)

    build_sys = data.get("build-system")
    if isinstance(build_sys, dict):
        reqs = build_sys.get("requires")
        if isinstance(reqs, list):
            for spec in reqs:
                if isinstance(spec, str):
                    pkg = _normalize_python_pkg(spec)
                    if pkg:
                        _collect_python_pkg(pkg, frameworks, build_tools)

    tool_sec = data.get("tool")
    if isinstance(tool_sec, dict):
        poetry = tool_sec.get("poetry")
        if isinstance(poetry, dict):
            build_tools.add("Poetry")
            deps = poetry.get("dependencies")
            if isinstance(deps, dict):
                for key in deps:
                    if isinstance(key, str) and key.lower() != "python":
                        _collect_python_pkg(key.lower().replace("_", "-"), frameworks, build_tools)
            groups = poetry.get("group")
            if isinstance(groups, dict):
                for grp in groups.values():
                    if isinstance(grp, dict) and isinstance(grp.get("dependencies"), dict):
                        for key in grp["dependencies"]:
                            if isinstance(key, str):
                                _collect_python_pkg(
                                    key.lower().replace("_", "-"), frameworks, build_tools
                                )
        for tool_name, label in (("pytest", "pytest"), ("ruff", "Ruff"), ("mypy", "mypy")):
            if tool_name in tool_sec:
                build_tools.add(label)

    return ManifestSignals(
        frameworks=tuple(sorted(frameworks)),
        runtimes=tuple(sorted(runtimes)),
        build_tools=tuple(sorted(build_tools)),
    )


def _parse_cargo_toml(text: str) -> ManifestSignals:
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return ManifestSignals(partial_reason="MANIFEST_PARSE_SKIPPED")
    if not isinstance(data, dict):
        return ManifestSignals(partial_reason="MANIFEST_PARSE_SKIPPED")

    frameworks: set[str] = set()
    for section in ("dependencies", "dev-dependencies", "build-dependencies"):
        deps = data.get(section)
        if not isinstance(deps, dict):
            continue
        for crate_name in deps:
            if isinstance(crate_name, str):
                key = crate_name.strip().lower()
                if key in RUST_CRATE_FRAMEWORKS:
                    frameworks.add(RUST_CRATE_FRAMEWORKS[key])

    return ManifestSignals(
        frameworks=tuple(sorted(frameworks)),
        runtimes=("Rust",),
        build_tools=("Cargo",),
    )


def _parse_requirements_txt(text: str) -> ManifestSignals:
    frameworks: set[str] = set()
    build_tools: set[str] = {"pip"}
    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        pkg = _normalize_python_pkg(line)
        if pkg:
            _collect_python_pkg(pkg, frameworks, build_tools)
    return ManifestSignals(
        frameworks=tuple(sorted(frameworks)),
        runtimes=("Python",),
        build_tools=tuple(sorted(build_tools)),
    )


def _parse_go_mod(text: str) -> ManifestSignals:
    frameworks: set[str] = set()
    runtimes: set[str] = set()
    if _GO_VERSION_RE.search(text) or "module " in text:
        runtimes.add("Go")

    for line in text.splitlines():
        m = _GO_REQUIRE_RE.match(line)
        if not m:
            continue
        mod_path = m.group(1)
        for prefix, label in GO_MODULE_FRAMEWORKS.items():
            if mod_path == prefix or mod_path.startswith(f"{prefix}/"):
                frameworks.add(label)

    return ManifestSignals(
        frameworks=tuple(sorted(frameworks)),
        runtimes=tuple(sorted(runtimes)),
        build_tools=("Go Modules",),
    )


def _parse_gemfile(text: str) -> ManifestSignals:
    frameworks: set[str] = set()
    for line in text.splitlines():
        m = _GEM_RE.match(line)
        if m:
            gem = m.group(1).lower()
            if gem in RUBY_GEM_FRAMEWORKS:
                frameworks.add(RUBY_GEM_FRAMEWORKS[gem])
    return ManifestSignals(
        frameworks=tuple(sorted(frameworks)),
        runtimes=("Ruby",),
        build_tools=("Bundler",),
    )


def _parse_workflow_yaml(text: str) -> ManifestSignals:
    ci_infra: set[str] = {"GitHub Actions"}
    runtimes: set[str] = set()
    ci_tools: set[str] = set()
    for line in text.splitlines():
        m = _WORKFLOW_USES_RE.match(line)
        if not m:
            continue
        action = m.group(1).lower()
        if action.startswith("actions/setup-python"):
            runtimes.add("Python")
        elif action.startswith("actions/setup-node"):
            runtimes.add("Node.js")
        elif action.startswith("actions/setup-go"):
            runtimes.add("Go")
        elif action.startswith("docker/"):
            ci_infra.add("Docker")
        elif action.startswith("hashicorp/setup-terraform"):
            ci_infra.add("Terraform")
    return ManifestSignals(
        runtimes=tuple(sorted(runtimes)),
        build_tools=tuple(sorted(ci_tools)),
        ci_infra=tuple(sorted(ci_infra)),
    )


def _parse_compose_yaml(text: str) -> ManifestSignals:
    ci_infra: set[str] = {"Docker Compose", "Docker"}
    for line in text.splitlines():
        m = _COMPOSE_IMAGE_RE.match(line)
        if not m:
            continue
        image_ref = m.group(1).lower()
        repo_part = image_ref.split(":", 1)[0].split("@", 1)[0]
        base_img = repo_part.rsplit("/", 1)[-1]
        for key, label in COMPOSE_IMAGE_SERVICES.items():
            if base_img == key or base_img.startswith(f"{key}-"):
                ci_infra.add(label)
    return ManifestSignals(ci_infra=tuple(sorted(ci_infra)))


def _parse_pom_xml(text: str) -> ManifestSignals:
    if _XML_UNSAFE_DECL_RE.search(text):
        return ManifestSignals(partial_reason="UNSAFE_XML_DECLARATION")

    frameworks: set[str] = set()
    build_tools: set[str] = {"Maven"}
    runtimes: set[str] = {"JVM"}
    for tag, value in _XML_TAG_RE.findall(text):
        val = value.strip().lower()
        if tag in ("artifactId", "groupId"):
            if "spring-boot" in val:
                frameworks.add("Spring Boot")
            elif "quarkus" in val:
                frameworks.add("Quarkus")
            elif "micronaut" in val:
                frameworks.add("Micronaut")
            elif "junit" in val:
                build_tools.add("JUnit")

    return ManifestSignals(
        frameworks=tuple(sorted(frameworks)),
        runtimes=tuple(sorted(runtimes)),
        build_tools=tuple(sorted(build_tools)),
    )


def _parse_csproj(text: str) -> ManifestSignals:
    if _XML_UNSAFE_DECL_RE.search(text):
        return ManifestSignals(partial_reason="UNSAFE_XML_DECLARATION")

    frameworks: set[str] = set()
    build_tools: set[str] = {"MSBuild"}
    runtimes: set[str] = {".NET"}

    sdk_match = _CSPROJ_SDK_RE.search(text)
    if sdk_match and "web" in sdk_match.group(1).lower():
        frameworks.add("ASP.NET Core")

    for pkg in _CSPROJ_PKG_RE.findall(text):
        low = pkg.strip().lower()
        if low.startswith("microsoft.aspnetcore"):
            frameworks.add("ASP.NET Core")
        elif low.startswith("microsoft.entityframeworkcore"):
            frameworks.add("Entity Framework Core")
        elif low == "xunit" or low.startswith("xunit."):
            build_tools.add("xUnit")
        elif low == "nunit":
            build_tools.add("NUnit")

    return ManifestSignals(
        frameworks=tuple(sorted(frameworks)),
        runtimes=tuple(sorted(runtimes)),
        build_tools=tuple(sorted(build_tools)),
    )


def parse_manifest_signals(path: str, raw_bytes: bytes | None) -> ManifestSignals:
    """Safely extract curated non-secret stack signals from a bounded verified file."""
    lower = path.lower()
    name = posixpath.basename(lower)
    _, ext = posixpath.splitext(name)

    if name == "dockerfile" or name.startswith("dockerfile.") or name.endswith(".dockerfile") or name == "containerfile":
        return ManifestSignals(ci_infra=("Docker",))
    if name == "chart.yaml":
        return ManifestSignals(ci_infra=("Helm", "Kubernetes"))
    if ext in (".tf", ".tfvars"):
        return ManifestSignals(ci_infra=("Terraform",))
    if name.startswith("tsconfig") and ext == ".json":
        return ManifestSignals(build_tools=("TypeScript Compiler",))

    if raw_bytes is None:
        return ManifestSignals()
    try:
        text = raw_bytes.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return ManifestSignals(partial_reason="MANIFEST_PARSE_SKIPPED")

    if text.startswith("\ufeff"):
        text = text[1:]

    if name == "package.json":
        return _parse_package_json(text)
    if name == "composer.json":
        return _parse_composer_json(text)
    if name == "pyproject.toml":
        return _parse_pyproject_toml(text)
    if name == "cargo.toml":
        return _parse_cargo_toml(text)
    if name.startswith("requirements") and ext == ".txt":
        return _parse_requirements_txt(text)
    if name == "go.mod":
        return _parse_go_mod(text)
    if name == "gemfile":
        return _parse_gemfile(text)
    if ".github/workflows/" in lower and ext in (".yml", ".yaml"):
        return _parse_workflow_yaml(text)
    if name.startswith(("docker-compose", "compose.")) and ext in (".yml", ".yaml"):
        return _parse_compose_yaml(text)
    if name == "pom.xml":
        return _parse_pom_xml(text)
    if ext == ".csproj":
        return _parse_csproj(text)

    return ManifestSignals()
