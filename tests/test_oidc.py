# tests/test_oidc.py
import time
import pytest
import base64
from unittest.mock import AsyncMock, patch, MagicMock
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.responses import JSONResponse
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import serialization
from jose import jwt

# ── Test RSA key pair (generated once per test session) ──────────────────────
_PRIVATE_KEY = rsa.generate_private_key(
    public_exponent=65537, key_size=2048, backend=default_backend()
)
_PUBLIC_KEY = _PRIVATE_KEY.public_key()
_KID = "test-key-1"


def _jwks_payload() -> dict:
    """Build a JWKS dict from the test public key."""
    nums = _PUBLIC_KEY.public_numbers()

    def b64(n: int) -> str:
        length = (n.bit_length() + 7) // 8
        return base64.urlsafe_b64encode(n.to_bytes(length, "big")).rstrip(b"=").decode()

    return {"keys": [{"kty": "RSA", "kid": _KID, "use": "sig", "alg": "RS256",
                      "n": b64(nums.n), "e": b64(nums.e)}]}


def _make_token(**overrides) -> str:
    payload = {
        "sub": "user-123",
        "iss": "https://test-provider.com",
        "aud": "test-gateway",
        "exp": int(time.time()) + 3600,
        "rate_limit_rpm": 60,
        **overrides,
    }
    pem = _PRIVATE_KEY.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    return jwt.encode(payload, pem, algorithm="RS256", headers={"kid": _KID})


@pytest.fixture
def oidc_app():
    """Minimal FastAPI app with OIDCMiddleware and a protected test route."""
    from app.middleware.oidc import OIDCMiddleware, _reset_cache

    _reset_cache()
    app = FastAPI()
    app.add_middleware(OIDCMiddleware)

    @app.get("/v1/test")
    async def protected(request: Request):
        return {"user_id": request.state.user_id,
                "rate_limit_rpm": request.state.rate_limit_rpm}

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    return app


@pytest.fixture
def client(oidc_app):
    with TestClient(oidc_app, raise_server_exceptions=False) as c:
        yield c


@pytest.fixture(autouse=True)
def mock_jwks(oidc_app):
    """Patch httpx so JWKS fetch returns our test public key."""
    import httpx
    from unittest.mock import MagicMock

    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.json.return_value = _jwks_payload()

    with patch("app.middleware.oidc.httpx.AsyncClient") as mock_client_cls:
        mock_client = AsyncMock()
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=False)
        mock_client.get = AsyncMock(return_value=mock_response)
        mock_client_cls.return_value = mock_client
        yield


def test_valid_token_passes(client):
    token = _make_token()
    resp = client.get("/v1/test", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.json()["user_id"] == "user-123"
    assert resp.json()["rate_limit_rpm"] == 60


def test_missing_token_returns_401(client):
    resp = client.get("/v1/test")
    assert resp.status_code == 401


def test_malformed_token_returns_401(client):
    resp = client.get("/v1/test", headers={"Authorization": "Bearer not.a.jwt"})
    assert resp.status_code == 401


def test_expired_token_returns_401(client):
    token = _make_token(exp=int(time.time()) - 10)
    resp = client.get("/v1/test", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


def test_wrong_audience_returns_401(client):
    token = _make_token(aud="wrong-audience")
    resp = client.get("/v1/test", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 401


def test_health_skips_auth(client):
    resp = client.get("/health")
    assert resp.status_code == 200


def test_default_rate_limit_when_claim_missing(client):
    token = _make_token()
    # Remove rate_limit_rpm — encode manually without it
    pem = _PRIVATE_KEY.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    payload = {"sub": "user-123", "iss": "https://test-provider.com",
               "aud": "test-gateway", "exp": int(time.time()) + 3600}
    no_limit_token = jwt.encode(payload, pem, algorithm="RS256",
                                headers={"kid": _KID})
    resp = client.get("/v1/test", headers={"Authorization": f"Bearer {no_limit_token}"})
    assert resp.status_code == 200
    assert resp.json()["rate_limit_rpm"] == 60  # OIDC_DEFAULT_RATE_LIMIT from conftest
