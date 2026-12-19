"""Comprehensive Stage 2D-1 tests: snapshot pinning, inventory, tree, metadata & security."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.github.read_service import EMPTY_BYTES_SHA256, MAX_REDACTION_FINDINGS_RETURNED
from app.models.github import (
    GitHubRepository,
    GitHubRepositoryClassificationRun,
    GitHubRepositoryFile,
    GitHubRepositoryFileClassification,
    GitHubRepositorySync,
)
from app.models.user import User
from app.services.storage_service import LocalStorageBackend
from tests.conftest import register_and_login


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _create_user_and_repo(
    client: TestClient,
    db: Session,
    *,
    email: str,
    full_name: str = "acme-ai/raiha-core",
    github_repo_id: int = 9001,
) -> tuple[dict[str, str], User, GitHubRepository]:
    token_payload = register_and_login(
        client, full_name=email.split("@", 1)[0], email=email
    )
    headers = _auth_headers(token_payload["access_token"])
    user = db.query(User).filter(User.email == email).one()
    owner_login, name = full_name.split("/", 1)
    repo = GitHubRepository(
        owner_id=user.id,
        github_repo_id=github_repo_id,
        full_name=full_name,
        owner_login=owner_login,
        name=name,
        html_url=f"https://github.com/{full_name}",
        default_branch="main",
        is_private=True,
        visibility="private",
        is_accessible=True,
        sync_status="not_synced",
        intelligence_level="none",
    )
    db.add(repo)
    db.commit()
    db.refresh(repo)
    return headers, user, repo


def _create_sync(
    db: Session,
    repo: GitHubRepository,
    *,
    commit_sha: str,
    sync_scope: str = "full_pipeline",
    status_value: str = "completed",
    activate: bool = True,
) -> GitHubRepositorySync:
    sync_row = GitHubRepositorySync(
        repository_id=repo.id,
        owner_id=repo.owner_id,
        branch=repo.default_branch,
        commit_sha=commit_sha,
        tree_sha=f"tree-{commit_sha}",
        sync_mode="auto",
        sync_scope=sync_scope,
        files_indexed=(sync_scope != "tree_discovery"),
        status=status_value,
        completed_at=datetime.now(timezone.utc),
    )
    db.add(sync_row)
    db.flush()
    if activate:
        repo.active_sync_id = sync_row.id
        repo.last_synced_commit_sha = commit_sha
        repo.sync_status = "sources_retrieved" if sync_scope != "tree_discovery" else "tree_discovered"
        repo.intelligence_level = "sources_redacted" if sync_scope != "tree_discovery" else "tree_only"
    db.commit()
    db.refresh(sync_row)
    db.refresh(repo)
    return sync_row


def _add_file(
    db: Session,
    repo: GitHubRepository,
    sync_row: GitHubRepositorySync,
    *,
    path: str,
    size_bytes: int = 120,
    sanitized_size_bytes: int | None = 110,
    git_mode: str = "100644",
    is_binary: bool = False,
    is_symlink: bool = False,
    is_submodule: bool = False,
    encoding: str | None = "utf-8",
    retrieval_status: str = "retrieved",
    redaction_status: str = "clean",
    skip_reason: str | None = None,
    sanitized_storage_key: str | None = "auto",
    sanitized_sha256: str | None = "auto",
    redactions_count: int = 0,
    redaction_findings: list[dict] | None = None,
    error_code: str | None = None,
) -> GitHubRepositoryFile:
    blob_sha = hashlib.sha1(path.encode("utf-8")).hexdigest()
    if sanitized_storage_key == "auto":
        if retrieval_status == "retrieved" and not is_binary and not is_symlink and not is_submodule:
            if sanitized_size_bytes == 0:
                resolved_key = None
            else:
                resolved_key = f"github_repos/{repo.owner_id}/{repo.id}/{blob_sha}_sanitized.txt"
        else:
            resolved_key = None
    else:
        resolved_key = sanitized_storage_key

    if sanitized_sha256 == "auto":
        if retrieval_status == "retrieved" and not is_binary and not is_symlink and not is_submodule:
            if sanitized_size_bytes == 0:
                resolved_sha = EMPTY_BYTES_SHA256
            else:
                resolved_sha = hashlib.sha256(f"{sync_row.id}:{path}".encode("utf-8")).hexdigest()
        else:
            resolved_sha = None
    else:
        resolved_sha = sanitized_sha256

    file_row = GitHubRepositoryFile(
        sync_id=sync_row.id,
        repository_id=repo.id,
        owner_id=repo.owner_id,
        commit_sha=sync_row.commit_sha or "empty",
        path=path,
        git_mode=git_mode,
        blob_sha=blob_sha,
        size_bytes=size_bytes,
        sanitized_size_bytes=sanitized_size_bytes,
        is_binary=is_binary,
        is_symlink=is_symlink,
        is_submodule=is_submodule,
        encoding=encoding,
        retrieval_status=retrieval_status,
        redaction_status=redaction_status,
        skip_reason=skip_reason,
        sanitized_storage_key=resolved_key,
        sanitized_sha256=resolved_sha,
        redactions_count=redactions_count,
        redaction_findings=redaction_findings or [],
        error_code=error_code,
        processed_at=datetime.now(timezone.utc),
    )
    db.add(file_row)
    db.flush()
    return file_row


def _create_classification_run(
    db: Session,
    repo: GitHubRepository,
    sync_row: GitHubRepositorySync,
    *,
    is_active: bool = True,
    classifier_version: str = "2c.1.0",
    status_value: str = "completed",
) -> GitHubRepositoryClassificationRun:
    run = GitHubRepositoryClassificationRun(
        sync_id=sync_row.id,
        repository_id=repo.id,
        owner_id=repo.owner_id,
        commit_sha=sync_row.commit_sha or "empty",
        classifier_version=classifier_version,
        status=status_value,
        is_active=is_active,
        completed_at=datetime.now(timezone.utc),
    )
    db.add(run)
    db.flush()
    return run


def _add_file_classification(
    db: Session,
    run: GitHubRepositoryClassificationRun,
    file_row: GitHubRepositoryFile,
    *,
    language: str | None = "Python",
    category: str = "source",
    is_test: bool = False,
    is_config: bool = False,
    is_infrastructure: bool = False,
    is_documentation: bool = False,
    is_build: bool = False,
    is_manifest: bool = False,
    is_generated: bool = False,
    detection_method: str = "extension",
    confidence: str = "high",
    classification_status: str = "classified",
) -> GitHubRepositoryFileClassification:
    fc = GitHubRepositoryFileClassification(
        classification_run_id=run.id,
        file_id=file_row.id,
        sync_id=file_row.sync_id,
        repository_id=file_row.repository_id,
        owner_id=file_row.owner_id,
        path=file_row.path,
        classification_status=classification_status,
        primary_language=language,
        file_category=category,
        is_test=is_test,
        is_config=is_config,
        is_infrastructure=is_infrastructure,
        is_documentation=is_documentation,
        is_build=is_build,
        is_manifest=is_manifest,
        is_generated=is_generated,
        detection_method=detection_method,
        confidence=confidence,
        classifier_version=run.classifier_version,
    )
    db.add(fc)
    db.flush()
    return fc


def test_stage2d1_empty_and_tree_only_snapshots(
    client: TestClient, db_session: Session
) -> None:
    headers, _, repo = _create_user_and_repo(
        client, db_session, email="stage2d1_empty@example.com"
    )

    # 1. No active snapshot at all
    files_res = client.get(f"/api/v1/github/repositories/{repo.id}/files", headers=headers)
    assert files_res.status_code == 200
    assert files_res.json() == {
        "repository_id": str(repo.id),
        "has_source_snapshot": False,
        "sync_id": None,
        "commit_sha": None,
        "branch": None,
        "sync_scope": None,
        "classification_run_id": None,
        "classifier_version": None,
        "total": 0,
        "limit": 50,
        "offset": 0,
        "items": [],
    }

    tree_res = client.get(f"/api/v1/github/repositories/{repo.id}/tree", headers=headers)
    assert tree_res.status_code == 200
    assert tree_res.json() == {
        "repository_id": str(repo.id),
        "has_source_snapshot": False,
        "sync_id": None,
        "commit_sha": None,
        "branch": None,
        "sync_scope": None,
        "classification_run_id": None,
        "classifier_version": None,
        "dir_path": "",
        "total_entries": 0,
        "directories": [],
        "files": [],
    }

    detail_res = client.get(
        f"/api/v1/github/repositories/{repo.id}/files/{uuid.uuid4()}", headers=headers
    )
    assert detail_res.status_code == 404

    # 2. Active tree_discovery-only snapshot must never pretend to have source files
    tree_sync = _create_sync(
        db_session, repo, commit_sha="tree-only-sha", sync_scope="tree_discovery"
    )
    stray_file = _add_file(db_session, repo, tree_sync, path="README.md")
    db_session.commit()

    files_tree_only = client.get(
        f"/api/v1/github/repositories/{repo.id}/files", headers=headers
    )
    assert files_tree_only.status_code == 200
    body = files_tree_only.json()
    assert body["has_source_snapshot"] is False
    assert body["sync_id"] == str(tree_sync.id)
    assert body["commit_sha"] == "tree-only-sha"
    assert body["sync_scope"] == "tree_discovery"
    assert body["total"] == 0
    assert body["items"] == []

    tree_tree_only = client.get(
        f"/api/v1/github/repositories/{repo.id}/tree", headers=headers
    )
    assert tree_tree_only.status_code == 200
    tbody = tree_tree_only.json()
    assert tbody["has_source_snapshot"] is False
    assert tbody["sync_id"] == str(tree_sync.id)
    assert tbody["total_entries"] == 0
    assert tbody["directories"] == []
    assert tbody["files"] == []

    detail_tree_only = client.get(
        f"/api/v1/github/repositories/{repo.id}/files/{stray_file.id}",
        headers=headers,
    )
    assert detail_tree_only.status_code == 404


def test_stage2d1_snapshot_pinning_rotation_and_cross_snapshot_isolation(
    client: TestClient, db_session: Session
) -> None:
    headers, _, repo = _create_user_and_repo(
        client, db_session, email="stage2d1_snap@example.com"
    )
    sync1 = _create_sync(db_session, repo, commit_sha="commit-c1", sync_scope="full_pipeline")
    f1_a = _add_file(db_session, repo, sync1, path="a.py")
    f1_b = _add_file(db_session, repo, sync1, path="b.py")
    f1_c = _add_file(db_session, repo, sync1, path="c.py")

    run1_old = _create_classification_run(
        db_session, repo, sync1, is_active=False, classifier_version="2c.0.9", status_value="superseded"
    )
    _add_file_classification(db_session, run1_old, f1_a, language="OldLang", category="other")
    run1_active = _create_classification_run(
        db_session, repo, sync1, is_active=True, classifier_version="2c.1.0"
    )
    _add_file_classification(db_session, run1_active, f1_a, language="Python", category="source")
    _add_file_classification(db_session, run1_active, f1_b, language="Python", category="source")
    _add_file_classification(db_session, run1_active, f1_c, language="Python", category="source")
    db_session.commit()

    # Initial page 1 pins sync1 and picks ONLY active run1_active classification
    p1 = client.get(
        f"/api/v1/github/repositories/{repo.id}/files?limit=2&offset=0",
        headers=headers,
    )
    assert p1.status_code == 200
    p1_json = p1.json()
    assert p1_json["sync_id"] == str(sync1.id)
    assert p1_json["classification_run_id"] == str(run1_active.id)
    assert p1_json["total"] == 3
    assert [it["path"] for it in p1_json["items"]] == ["a.py", "b.py"]
    assert p1_json["items"][0]["classification"]["language"] == "Python"

    # Rotate snapshot to sync2 & delete sync1 files (Stage 2B activation semantics)
    sync2 = _create_sync(db_session, repo, commit_sha="commit-c2", sync_scope="full_pipeline")
    f2_x = _add_file(db_session, repo, sync2, path="z_new.rs")
    run2 = _create_classification_run(
        db_session, repo, sync2, is_active=True, classifier_version="2c.2.0"
    )
    _add_file_classification(db_session, run2, f2_x, language="Rust", category="source")
    db_session.execute(
        delete(GitHubRepositoryFile).where(GitHubRepositoryFile.sync_id == sync1.id)
    )
    sync1.status = "superseded"
    db_session.commit()

    # Continuing pagination or navigating tree/detail with old sync1 MUST fail closed with 409 GITHUB_SNAPSHOT_CHANGED
    for stale_url in (
        f"/api/v1/github/repositories/{repo.id}/files?sync_id={sync1.id}&limit=2&offset=2",
        f"/api/v1/github/repositories/{repo.id}/tree?sync_id={sync1.id}",
        f"/api/v1/github/repositories/{repo.id}/files/{f1_a.id}?sync_id={sync1.id}",
    ):
        stale_res = client.get(stale_url, headers=headers)
        assert stale_res.status_code == 409, stale_url
        assert "GITHUB_SNAPSHOT_CHANGED" in stale_res.json()["detail"]
        assert str(sync2.id) in stale_res.json()["detail"]
        assert stale_res.headers.get("X-GitHub-Error-Code") == "GITHUB_SNAPSHOT_CHANGED"
        assert stale_res.headers.get("X-GitHub-Active-Sync-Id") == str(sync2.id)

    # Fresh unpinned request returns cleanly from sync2 + run2 without any sync1 contamination
    p_new = client.get(
        f"/api/v1/github/repositories/{repo.id}/files?limit=10&offset=0",
        headers=headers,
    )
    assert p_new.status_code == 200
    p_new_json = p_new.json()
    assert p_new_json["sync_id"] == str(sync2.id)
    assert p_new_json["classification_run_id"] == str(run2.id)
    assert p_new_json["total"] == 1
    assert [it["path"] for it in p_new_json["items"]] == ["z_new.rs"]
    assert p_new_json["items"][0]["classification"]["language"] == "Rust"


def test_stage2d1_path_filtering_like_escaping_and_validation(
    client: TestClient, db_session: Session
) -> None:
    headers, _, repo = _create_user_and_repo(
        client, db_session, email="stage2d1_paths@example.com"
    )
    sync1 = _create_sync(db_session, repo, commit_sha="commit-path-1")
    for p in (
        "src/app.py",
        "src/nested/util.py",
        "src-old/app.py",
        "src_v2/app.py",
        "literal_pct/100%_done.txt",
        "literal_pct/1000_not_match.txt",
        "100%_dir/only_here.py",
        "100XYZdir/should_not_match.py",
        "literal_under/foo_bar.py",
        "literal_under/fooXbar.py",
        "literal_slash_note.txt",
        "README.md",
    ):
        _add_file(db_session, repo, sync1, path=p)
    db_session.commit()

    # dir_path="src" MUST exclude src-old and src_v2
    src_res = client.get(
        f"/api/v1/github/repositories/{repo.id}/files?dir_path=src",
        headers=headers,
    )
    assert src_res.status_code == 200
    assert [it["path"] for it in src_res.json()["items"]] == [
        "src/app.py",
        "src/nested/util.py",
    ]

    src_tree = client.get(
        f"/api/v1/github/repositories/{repo.id}/tree?dir_path=src",
        headers=headers,
    )
    assert src_tree.status_code == 200
    st = src_tree.json()
    assert [d["path"] for d in st["directories"]] == ["src/nested"]
    assert [f["path"] for f in st["files"]] == ["src/app.py"]

    # Literal '%' and '_' in search MUST NOT act as SQL wildcards
    pct_res = client.get(
        f"/api/v1/github/repositories/{repo.id}/files",
        params={"search": "100%"},
        headers=headers,
    )
    assert pct_res.status_code == 200
    assert [it["path"] for it in pct_res.json()["items"]] == [
        "100%_dir/only_here.py",
        "literal_pct/100%_done.txt",
    ]

    under_res = client.get(
        f"/api/v1/github/repositories/{repo.id}/files",
        params={"search": "foo_bar"},
        headers=headers,
    )
    assert under_res.status_code == 200
    assert [it["path"] for it in under_res.json()["items"]] == [
        "literal_under/foo_bar.py"
    ]

    # dir_path with literal '%' and '_' must NOT match wildcard siblings
    pct_dir = client.get(
        f"/api/v1/github/repositories/{repo.id}/files",
        params={"dir_path": "100%_dir"},
        headers=headers,
    )
    assert pct_dir.status_code == 200
    assert [it["path"] for it in pct_dir.json()["items"]] == ["100%_dir/only_here.py"]

    pct_dir_tree = client.get(
        f"/api/v1/github/repositories/{repo.id}/tree",
        params={"dir_path": "100%_dir"},
        headers=headers,
    )
    assert pct_dir_tree.status_code == 200
    assert [f["path"] for f in pct_dir_tree.json()["files"]] == [
        "100%_dir/only_here.py"
    ]

    # Literal backslash search does not fail or match unrelated underscore paths
    bs_res = client.get(
        f"/api/v1/github/repositories/{repo.id}/files",
        params={"search": "\\"},
        headers=headers,
    )
    assert bs_res.status_code == 200
    assert bs_res.json()["total"] == 0

    # Invalid dir_path must return 422 GITHUB_INVALID_PATH on both /files and /tree
    invalid_paths = [
        "../etc",
        "src/../etc",
        "/src",
        "src/",
        "src//nested",
        ".",
        "..",
        "src\\app",
        "src\x00bad",
        "src\nbad",
        "   ",
        "a" * 1025,
    ]
    for bad in invalid_paths:
        for endpoint in ("files", "tree"):
            r = client.get(
                f"/api/v1/github/repositories/{repo.id}/{endpoint}",
                params={"dir_path": bad},
                headers=headers,
            )
            assert r.status_code == 422, f"{endpoint} accepted invalid dir_path={bad!r}"
            assert "GITHUB_INVALID_PATH" in r.json()["detail"]
            assert r.headers.get("X-GitHub-Error-Code") == "GITHUB_INVALID_PATH"

    # Control chars / NUL in search must fail 422
    bad_search = client.get(
        f"/api/v1/github/repositories/{repo.id}/files",
        params={"search": "abc\x00def"},
        headers=headers,
    )
    assert bad_search.status_code == 422


def test_stage2d1_sorting_filters_and_deterministic_pagination(
    client: TestClient, db_session: Session
) -> None:
    headers, _, repo = _create_user_and_repo(
        client, db_session, email="stage2d1_sort@example.com"
    )
    sync1 = _create_sync(db_session, repo, commit_sha="commit-sort-1")
    run1 = _create_classification_run(db_session, repo, sync1, is_active=True)

    specs = [
        ("a.py", 100, 90, "Python", "source", False, False, "retrieved"),
        ("b.py", 100, 120, "Python", "test", True, False, "retrieved"),
        ("dist/bundle.js", 500, 500, "JavaScript", "source", False, True, "retrieved"),
        ("docs/guide.md", 300, 300, "Markdown", "documentation", False, False, "retrieved"),
        ("c_unclassified.bin", 200, None, None, None, False, False, "skipped"),
    ]
    for p, sz, ssz, lang, cat, is_t, is_g, rstat in specs:
        frow = _add_file(
            db_session,
            repo,
            sync1,
            path=p,
            size_bytes=sz,
            sanitized_size_bytes=ssz,
            is_binary=(rstat == "skipped"),
            retrieval_status=rstat,
            redaction_status=("clean" if rstat == "retrieved" else "not_applicable"),
            skip_reason=("binary" if rstat == "skipped" else None),
        )
        if lang is not None and cat is not None:
            _add_file_classification(
                db_session,
                run1,
                frow,
                language=lang,
                category=cat,
                is_test=is_t,
                is_generated=is_g,
            )
    db_session.commit()

    # Paginate size_bytes asc with tie-breaker path asc (a.py before b.py)
    p1 = client.get(
        f"/api/v1/github/repositories/{repo.id}/files",
        params={"sort_by": "size_bytes", "sort_order": "asc", "limit": 2, "offset": 0},
        headers=headers,
    ).json()
    p2 = client.get(
        f"/api/v1/github/repositories/{repo.id}/files",
        params={"sort_by": "size_bytes", "sort_order": "asc", "limit": 2, "offset": 2},
        headers=headers,
    ).json()
    p3 = client.get(
        f"/api/v1/github/repositories/{repo.id}/files",
        params={"sort_by": "size_bytes", "sort_order": "asc", "limit": 2, "offset": 4},
        headers=headers,
    ).json()
    assert p1["total"] == p2["total"] == p3["total"] == 5
    combined = [i["path"] for i in (p1["items"] + p2["items"] + p3["items"])]
    assert combined == [
        "a.py",
        "b.py",
        "c_unclassified.bin",
        "docs/guide.md",
        "dist/bundle.js",
    ]

    # offset past end preserves total & empty items
    past = client.get(
        f"/api/v1/github/repositories/{repo.id}/files",
        params={"limit": 50, "offset": 50},
        headers=headers,
    )
    assert past.status_code == 200
    assert past.json()["total"] == 5
    assert past.json()["items"] == []

    # Filters: language, category, is_test, is_generated, retrieval_status
    f_lang = client.get(
        f"/api/v1/github/repositories/{repo.id}/files?language=Python&is_test=true",
        headers=headers,
    ).json()
    assert [i["path"] for i in f_lang["items"]] == ["b.py"]

    f_gen = client.get(
        f"/api/v1/github/repositories/{repo.id}/files?is_generated=true",
        headers=headers,
    ).json()
    assert [i["path"] for i in f_gen["items"]] == ["dist/bundle.js"]

    f_skip = client.get(
        f"/api/v1/github/repositories/{repo.id}/files?retrieval_status=skipped",
        headers=headers,
    ).json()
    assert [i["path"] for i in f_skip["items"]] == ["c_unclassified.bin"]

    # Sort by sanitized_size_bytes desc keeps NULL last
    desc_san = client.get(
        f"/api/v1/github/repositories/{repo.id}/files?sort_by=sanitized_size_bytes&sort_order=desc",
        headers=headers,
    ).json()
    assert [i["path"] for i in desc_san["items"]] == [
        "dist/bundle.js",
        "docs/guide.md",
        "b.py",
        "a.py",
        "c_unclassified.bin",
    ]

    # Sort by language and category keep NULL classifications last
    lang_asc = client.get(
        f"/api/v1/github/repositories/{repo.id}/files?sort_by=language&sort_order=asc",
        headers=headers,
    ).json()
    assert [i["path"] for i in lang_asc["items"]] == [
        "dist/bundle.js",  # JavaScript
        "docs/guide.md",   # Markdown
        "a.py",            # Python
        "b.py",            # Python
        "c_unclassified.bin",  # NULL last
    ]

    cat_asc = client.get(
        f"/api/v1/github/repositories/{repo.id}/files?sort_by=category&sort_order=asc",
        headers=headers,
    ).json()
    assert [i["path"] for i in cat_asc["items"]] == [
        "docs/guide.md",   # documentation
        "a.py",            # source
        "dist/bundle.js",  # source (tie-break path asc)
        "b.py",            # test
        "c_unclassified.bin",  # NULL last
    ]


def test_stage2d1_tree_rollups_submodules_and_empty_dir(
    client: TestClient, db_session: Session
) -> None:
    headers, _, repo = _create_user_and_repo(
        client, db_session, email="stage2d1_tree@example.com"
    )
    sync1 = _create_sync(db_session, repo, commit_sha="commit-tree-1")
    _add_file(
        db_session,
        repo,
        sync1,
        path="src/one.py",
        size_bytes=100,
        retrieval_status="retrieved",
        redaction_status="redacted",
        redactions_count=2,
    )
    _add_file(
        db_session,
        repo,
        sync1,
        path="src/sub/two.py",
        size_bytes=250,
        retrieval_status="retrieved",
        redaction_status="clean",
    )
    _add_file(
        db_session,
        repo,
        sync1,
        path="vendor/ext_lib",
        git_mode="160000",
        size_bytes=0,
        sanitized_size_bytes=None,
        is_submodule=True,
        retrieval_status="skipped",
        redaction_status="not_applicable",
        skip_reason="submodule",
    )
    _add_file(db_session, repo, sync1, path="README.md", size_bytes=50)
    db_session.commit()

    root_tree = client.get(
        f"/api/v1/github/repositories/{repo.id}/tree", headers=headers
    )
    assert root_tree.status_code == 200
    rt = root_tree.json()
    assert rt["dir_path"] == ""
    assert rt["total_entries"] == 3  # 2 dirs (src, vendor) + 1 file (README.md)
    assert rt["directories"] == [
        {
            "name": "src",
            "path": "src",
            "files_count": 2,
            "total_size_bytes": 350,
            "retrieved_files_count": 2,
            "redacted_files_count": 1,
        },
        {
            "name": "vendor",
            "path": "vendor",
            "files_count": 1,
            "total_size_bytes": 0,
            "retrieved_files_count": 0,
            "redacted_files_count": 0,
        },
    ]
    assert [f["name"] for f in rt["files"]] == ["README.md"]

    vendor_tree = client.get(
        f"/api/v1/github/repositories/{repo.id}/tree?dir_path=vendor",
        headers=headers,
    ).json()
    assert vendor_tree["directories"] == []
    assert len(vendor_tree["files"]) == 1
    assert vendor_tree["files"][0]["is_submodule"] is True
    assert vendor_tree["files"][0]["git_mode"] == "160000"

    # Submodule leaf cannot be expanded into child files
    submod_tree = client.get(
        f"/api/v1/github/repositories/{repo.id}/tree?dir_path=vendor/ext_lib",
        headers=headers,
    )
    assert submod_tree.status_code == 200
    assert submod_tree.json()["has_source_snapshot"] is True
    assert submod_tree.json()["total_entries"] == 0

    # Unknown subfolder returns valid empty tree
    missing_dir = client.get(
        f"/api/v1/github/repositories/{repo.id}/tree?dir_path=nonexistent",
        headers=headers,
    )
    assert missing_dir.status_code == 200
    assert missing_dir.json()["has_source_snapshot"] is True
    assert missing_dir.json()["total_entries"] == 0


def test_stage2d1_detail_ownership_sizes_redaction_findings_and_allowlists(
    client: TestClient, db_session: Session
) -> None:
    alice_h, _, alice_repo = _create_user_and_repo(
        client, db_session, email="stage2d1_alice@example.com", github_repo_id=9101
    )
    bob_h, _, bob_repo = _create_user_and_repo(
        client,
        db_session,
        email="stage2d1_bob@example.com",
        full_name="bob-org/secret-repo",
        github_repo_id=9102,
    )

    sync1 = _create_sync(db_session, alice_repo, commit_sha="commit-detail-1")
    run1 = _create_classification_run(db_session, alice_repo, sync1, is_active=True)

    # 125 persisted findings containing secret text & internal rule_id that MUST NOT leak
    raw_findings = [
        {
            "rule_id": f"internal_secret_rule_{i}",
            "category": "GITHUB_TOKEN" if i % 2 == 0 else "API_KEY",
            "line": 200 - i,
            "confidence": "high",
            "matched_text": f"ghp_SUPER_SECRET_VALUE_{i}",
            "extra_scanner_field": "internal_debug_info",
        }
        for i in range(125)
    ]
    redacted_file = _add_file(
        db_session,
        alice_repo,
        sync1,
        path="src/secrets_config.py",
        size_bytes=512,
        sanitized_size_bytes=480,
        retrieval_status="retrieved",
        redaction_status="redacted",
        redactions_count=125,
        redaction_findings=raw_findings,
    )
    _add_file_classification(
        db_session,
        run1,
        redacted_file,
        language="Python",
        category="config",
        is_config=True,
    )

    empty_valid_file = _add_file(
        db_session,
        alice_repo,
        sync1,
        path="src/__init__.py",
        size_bytes=0,
        sanitized_size_bytes=0,
        retrieval_status="retrieved",
        redaction_status="clean",
        sanitized_storage_key=None,
        sanitized_sha256=EMPTY_BYTES_SHA256,
    )
    binary_file = _add_file(
        db_session,
        alice_repo,
        sync1,
        path="assets/logo.png",
        size_bytes=2048,
        sanitized_size_bytes=None,
        is_binary=True,
        encoding=None,
        retrieval_status="skipped",
        redaction_status="not_applicable",
        skip_reason="binary",
    )
    symlink_file = _add_file(
        db_session,
        alice_repo,
        sync1,
        path="links/latest",
        git_mode="120000",
        size_bytes=14,
        sanitized_size_bytes=None,
        is_symlink=True,
        encoding=None,
        retrieval_status="skipped",
        redaction_status="not_applicable",
        skip_reason="symlink",
    )
    quarantined_file = _add_file(
        db_session,
        alice_repo,
        sync1,
        path="bad/quarantined.py",
        size_bytes=90,
        sanitized_size_bytes=0,
        retrieval_status="failed",
        redaction_status="quarantined",
        sanitized_storage_key=None,
        sanitized_sha256=None,
        error_code="SECRET_VERIFY_FAILED",
    )
    anomalous_empty = _add_file(
        db_session,
        alice_repo,
        sync1,
        path="bad/anomalous_empty.py",
        size_bytes=0,
        sanitized_size_bytes=0,
        retrieval_status="retrieved",
        redaction_status="clean",
        sanitized_storage_key="github_repos/unexpected/key.txt",
        sanitized_sha256=EMPTY_BYTES_SHA256,
    )
    db_session.commit()

    # Cross-user ownership checks MUST return 404 (never 403 or leak existence)
    for cross_url in (
        f"/api/v1/github/repositories/{alice_repo.id}/files",
        f"/api/v1/github/repositories/{alice_repo.id}/tree",
        f"/api/v1/github/repositories/{alice_repo.id}/files/{redacted_file.id}",
        f"/api/v1/github/repositories/{bob_repo.id}/files/{redacted_file.id}",
    ):
        assert client.get(cross_url, headers=bob_h).status_code == 404

    assert (
        client.get(
            f"/api/v1/github/repositories/{alice_repo.id}/files/{redacted_file.id}"
        ).status_code
        == 401
    )

    # Redacted file detail check
    det_res = client.get(
        f"/api/v1/github/repositories/{alice_repo.id}/files/{redacted_file.id}",
        headers=alice_h,
    )
    assert det_res.status_code == 200
    det = det_res.json()
    assert det["size_bytes"] == 512
    assert det["sanitized_size_bytes"] == 480
    assert det["has_sanitized_content"] is True
    assert det["redactions_count"] == 125
    assert det["redaction_findings_truncated"] is True
    assert len(det["redaction_findings"]) == MAX_REDACTION_FINDINGS_RETURNED

    # Strictly allowlisted finding keys and deterministic (line, category) sort
    assert [set(f.keys()) for f in det["redaction_findings"]] == [
        {"category", "line", "confidence"} for _ in range(MAX_REDACTION_FINDINGS_RETURNED)
    ]
    lines = [(f["line"], f["category"]) for f in det["redaction_findings"]]
    assert lines == sorted(lines)
    assert lines[0][0] == 76  # 200 - 124 = 76 is earliest line among 76..200

    # Zero leakage checks on serialized JSON
    raw_json_text = json.dumps(det)
    assert "sanitized_storage_key" not in raw_json_text
    assert "github_repos/" not in raw_json_text
    assert "internal_secret_rule_" not in raw_json_text
    assert "ghp_SUPER_SECRET_VALUE_" not in raw_json_text
    assert "internal_debug_info" not in raw_json_text

    # Classification allowlist verification
    assert set(det["classification"].keys()) == {
        "classification_status",
        "language",
        "category",
        "is_test",
        "is_config",
        "is_infrastructure",
        "is_documentation",
        "is_build",
        "is_manifest",
        "is_generated",
        "detection_method",
        "confidence",
    }

    # Content availability checks on empty / binary / symlink / quarantined records
    empty_det = client.get(
        f"/api/v1/github/repositories/{alice_repo.id}/files/{empty_valid_file.id}",
        headers=alice_h,
    ).json()
    assert empty_det["size_bytes"] == 0
    assert empty_det["sanitized_size_bytes"] == 0
    assert empty_det["has_sanitized_content"] is True

    for non_readable, expected_flag in (
        (binary_file, "is_binary"),
        (symlink_file, "is_symlink"),
        (quarantined_file, "redaction_status"),
    ):
        d = client.get(
            f"/api/v1/github/repositories/{alice_repo.id}/files/{non_readable.id}",
            headers=alice_h,
        ).json()
        assert d["has_sanitized_content"] is False
        assert d[expected_flag]

    anom_det = client.get(
        f"/api/v1/github/repositories/{alice_repo.id}/files/{anomalous_empty.id}",
        headers=alice_h,
    ).json()
    assert anom_det["has_sanitized_content"] is False

    list_q = client.get(
        f"/api/v1/github/repositories/{alice_repo.id}/files?search=bad/quarantined.py",
        headers=alice_h,
    ).json()
    assert list_q["items"][0]["error_code"] == "SECRET_VERIFY_FAILED"

    tree_q = client.get(
        f"/api/v1/github/repositories/{alice_repo.id}/tree?dir_path=bad",
        headers=alice_h,
    ).json()
    q_tree_entry = next(f for f in tree_q["files"] if f["name"] == "quarantined.py")
    assert q_tree_entry["error_code"] == "SECRET_VERIFY_FAILED"


def test_stage2d1_never_accesses_local_storage_or_github_network(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers, _, repo = _create_user_and_repo(
        client, db_session, email="stage2d1_no_io@example.com"
    )
    sync1 = _create_sync(db_session, repo, commit_sha="commit-no-io")
    f1 = _add_file(db_session, repo, sync1, path="main.py")
    db_session.commit()

    def _forbid_io(*args, **kwargs):
        raise AssertionError("Stage 2D-1 read endpoints must not touch local storage or network")

    monkeypatch.setattr(LocalStorageBackend, "read_bytes_bounded", _forbid_io)
    monkeypatch.setattr(LocalStorageBackend, "verify_sha256", _forbid_io)
    monkeypatch.setattr(LocalStorageBackend, "open_path", _forbid_io)

    assert (
        client.get(
            f"/api/v1/github/repositories/{repo.id}/files", headers=headers
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/github/repositories/{repo.id}/tree", headers=headers
        ).status_code
        == 200
    )
    assert (
        client.get(
            f"/api/v1/github/repositories/{repo.id}/files/{f1.id}", headers=headers
        ).status_code
        == 200
    )
