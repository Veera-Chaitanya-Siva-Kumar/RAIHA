from sqlalchemy import text


def test_database_connectivity(db_session):
    result = db_session.execute(text("SELECT 1")).scalar_one()
    assert result == 1


def test_root_and_v1_health_endpoints(client):
    for path in ("/health", "/api/v1/health"):
        res = client.get(path)
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "healthy"
        assert body["application"] == "ok"
        assert body["database"] == "connected"
        assert "version" in body
        # Ensure no secret or connection URI leaks
        serialized = str(body).lower()
        assert "postgresql" not in serialized
        assert "password" not in serialized
        assert "secret" not in serialized


def test_swagger_openapi_docs_available(client):
    res = client.get("/openapi.json")
    assert res.status_code == 200
    schema = res.json()
    assert "/api/v1/auth/login" in schema["paths"]
    assert "/api/v1/documents/upload" in schema["paths"]
    assert "/api/v1/projects" in schema["paths"]
