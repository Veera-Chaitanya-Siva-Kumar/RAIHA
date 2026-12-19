import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import get_settings
from app.core.database import Base, create_db_engine, get_db
from app.main import app


@pytest.fixture(scope="session")
def test_engine():
    settings = get_settings()
    if not settings.test_database_url:
        raise RuntimeError(
            "TEST_DATABASE_URL must be configured to run backend tests."
        )
    if settings.test_database_url == settings.database_url:
        raise RuntimeError(
            "TEST_DATABASE_URL must be separate from primary DATABASE_URL."
        )

    engine = create_db_engine(settings.test_database_url)
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    yield engine
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_database(test_engine):
    yield
    with test_engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE TABLE github_repository_vulnerability_skipped, "
                "github_repository_vulnerability_findings, "
                "github_repository_vulnerability_scans, "
                "osv_package_version_advisories, osv_package_version_cache, osv_advisories, "
                "github_repository_dependency_edges, "
                "github_repository_dependencies, github_repository_dependency_runs, "
                "github_repository_file_classifications, "
                "github_repository_classification_runs, "
                "github_blob_cleanup_tasks, github_repository_files, "
                "github_repository_syncs, github_sync_jobs, github_repositories, "
                "github_connections, github_oauth_states, "
                "vector_cleanup_tasks, document_chunks, document_extractions, document_processing_jobs, "
                "team_audit_logs, team_invitations, team_members, teams, user_settings, "
                "agent_messages, agent_conversations, agent_executions, agents, report_documents, reports, ai_usage_logs, documents, projects, refresh_tokens, users RESTART IDENTITY CASCADE"
            )
        )


@pytest.fixture()
def db_session(test_engine):
    TestingSessionLocal = sessionmaker(
        bind=test_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
        class_=Session,
    )
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def isolated_storage(tmp_path: Path, monkeypatch):
    storage_dir = tmp_path / "storage"
    storage_dir.mkdir(parents=True, exist_ok=True)
    settings = get_settings()
    monkeypatch.setattr(settings, "local_storage_dir", str(storage_dir))
    return storage_dir


@pytest.fixture()
def client(db_session: Session, isolated_storage: Path):
    def override_get_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def register_and_login(
    client: TestClient,
    *,
    full_name: str,
    email: str,
    password: str = "RaihaSecure123",
) -> dict:
    reg_res = client.post(
        "/api/v1/auth/register",
        json={"full_name": full_name, "email": email, "password": password},
    )
    assert reg_res.status_code == 201, reg_res.text

    login_res = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login_res.status_code == 200, login_res.text
    return login_res.json()
