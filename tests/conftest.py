import pytest
import asyncio
from unittest.mock import AsyncMock


@pytest.fixture(autouse=True)
def set_test_env(monkeypatch):
    """Set required env vars for every test and clear the settings cache."""
    monkeypatch.setenv("OIDC_ISSUER", "https://test-provider.com")
    monkeypatch.setenv("OIDC_AUDIENCE", "test-gateway")
    monkeypatch.setenv("OIDC_DEFAULT_RATE_LIMIT", "60")
    monkeypatch.setenv("JWKS_CACHE_TTL", "300")
    monkeypatch.setenv("KEYDB_URL", "redis://localhost:6379")
    monkeypatch.setenv("S3_BUCKET", "test-bucket")
    monkeypatch.setenv("S3_PREFIX", "logs")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-secret")
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    monkeypatch.setenv("LOG_DIR", "/tmp/test-logs")
    monkeypatch.setenv("S3_SYNC_INTERVAL", "300")
    monkeypatch.setenv("CONFIG_PATH", "/app/config.yaml")

    # Clear lru_cache so fresh Settings are loaded with test env vars
    from app.config import get_settings
    get_settings.cache_clear()

    yield

    get_settings.cache_clear()
