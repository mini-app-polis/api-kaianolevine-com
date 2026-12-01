from __future__ import annotations


async def test_health_endpoint_returns_ok(client) -> None:
    """Contract test for GET /health — liveness probe, no auth, no DB."""
    resp = await client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data == {"status": "ok"}


async def test_version_endpoint_returns_package_version(client) -> None:
    resp = await client.get("/version")
    assert resp.status_code == 200
    data = resp.json()
    assert "version" in data
    # pyproject uses full semver (e.g. 1.13.2)
    assert isinstance(data["version"], str)
    assert "." in data["version"]


async def test_version_endpoint_reports_the_image_commit(client, monkeypatch) -> None:
    monkeypatch.setenv("SOURCE_COMMIT", "abc123")
    resp = await client.get("/version")
    assert resp.json()["commit"] == "abc123"


async def test_version_endpoint_commit_is_null_outside_a_pipeline_build(
    client, monkeypatch
) -> None:
    monkeypatch.delenv("SOURCE_COMMIT", raising=False)
    resp = await client.get("/version")
    assert resp.json()["commit"] is None


async def test_root_redirects_to_docs(client) -> None:
    resp = await client.get("/", follow_redirects=False)
    assert resp.status_code == 307
    assert resp.headers["location"] == "/docs"


async def test_openapi_version_matches_version_endpoint(client) -> None:
    version_resp = await client.get("/version")
    openapi_resp = await client.get("/openapi.json")
    assert version_resp.status_code == 200
    assert openapi_resp.status_code == 200
    assert version_resp.json()["version"] == openapi_resp.json()["info"]["version"]


async def test_envelope_meta_version_matches_version_endpoint(client) -> None:
    version_resp = await client.get("/version")
    flags_resp = await client.get("/v1/flags")
    assert flags_resp.status_code == 200
    assert flags_resp.json()["meta"]["version"] == version_resp.json()["version"]
