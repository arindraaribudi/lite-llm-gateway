import pytest
from app.config import get_settings


def test_settings_load_required_fields():
    s = get_settings()
    assert s.oidc_issuer == "https://test-provider.com"
    assert s.oidc_audience == "test-gateway"
    assert s.keydb_url == "redis://localhost:6379"
    assert s.s3_bucket == "test-bucket"


def test_settings_defaults():
    s = get_settings()
    assert s.oidc_default_rate_limit == 60
    assert s.jwks_cache_ttl == 300
    assert s.s3_prefix == "logs"
    assert s.aws_region == "us-east-1"
    assert s.aws_endpoint_url is None
    assert s.log_dir == "/tmp/test-logs"
    assert s.s3_sync_interval == 300
    assert s.port == 8000


def test_settings_cached(monkeypatch):
    s1 = get_settings()
    s2 = get_settings()
    assert s1 is s2  # same object from lru_cache
