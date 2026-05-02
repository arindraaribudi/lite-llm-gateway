# Lite LLM Gateway Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a minimal, stateless LiteLLM proxy gateway for Raspberry Pi with OIDC auth, KeyDB rate limiting, JSONL observability, and async S3 sync.

**Architecture:** FastAPI app wrapping the litellm SDK (not the LiteLLM Proxy Server). OIDC JWT middleware validates every request and injects user identity. KeyDB stores per-user sliding-window rate limit counters. Each instance appends usage records to a local JSONL file; a background asyncio task rotates and uploads to S3 every 5 minutes.

**Tech Stack:** Python 3.11, FastAPI, uvicorn, litellm, python-jose[cryptography], httpx, redis-py (async), aioboto3, pydantic-settings, PyYAML, Docker, KeyDB

---

## File Map

```
lite-llm-gateway/
├── app/
│   ├── __init__.py
│   ├── main.py                   # FastAPI app, lifespan, middleware + router registration
│   ├── config.py                 # pydantic-settings Settings class + get_settings()
│   ├── state.py                  # module-level asyncio.Lock shared by logger + s3 worker
│   ├── middleware/
│   │   ├── __init__.py
│   │   ├── oidc.py               # OIDCMiddleware: JWKS cache, JWT validation, injects user_id
│   │   └── rate_limit.py         # RateLimitMiddleware: Lua sliding-window via KeyDB
│   ├── routes/
│   │   ├── __init__.py
│   │   └── proxy.py              # /v1/chat/completions, /v1/completions, /v1/embeddings, /v1/models
│   ├── callbacks/
│   │   ├── __init__.py
│   │   └── logger.py             # JSONLLogger(CustomLogger): async_log_success/failure → JSONL
│   └── workers/
│       ├── __init__.py
│       └── s3_sync.py            # s3_sync_worker(): rotate + upload loop, startup drain
├── tests/
│   ├── conftest.py               # env var fixtures, settings cache reset, shared test helpers
│   ├── test_config.py
│   ├── test_oidc.py
│   ├── test_rate_limit.py
│   ├── test_proxy.py
│   ├── test_logger.py
│   └── test_s3_sync.py
├── config.yaml
├── .env.example
├── requirements.txt
├── requirements-dev.txt
├── pyproject.toml                # pytest config only
├── Dockerfile
└── docker-compose.yml
```

---

## Task 1: Project Scaffolding

**Files:**
- Create: `requirements.txt`
- Create: `requirements-dev.txt`
- Create: `pyproject.toml`
- Create: `.env.example`
- Create: `app/__init__.py`, `app/middleware/__init__.py`, `app/routes/__init__.py`, `app/callbacks/__init__.py`, `app/workers/__init__.py`
- Create: `tests/conftest.py`

- [ ] **Step 1: Create requirements.txt**

```
fastapi>=0.111.0
uvicorn[standard]>=0.29.0
litellm>=1.40.0
python-jose[cryptography]>=3.3.0
httpx>=0.27.0
redis>=5.0.0
aioboto3>=13.0.0
pyyaml>=6.0.1
pydantic-settings>=2.3.0
```

- [ ] **Step 2: Create requirements-dev.txt**

```
pytest>=8.2.0
pytest-asyncio>=0.23.0
pytest-mock>=3.14.0
cryptography>=42.0.0
fakeredis>=2.23.0
```

- [ ] **Step 3: Create pyproject.toml**

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

- [ ] **Step 4: Create .env.example**

```bash
# OIDC
OIDC_ISSUER=https://your-provider.com
OIDC_AUDIENCE=your-gateway
OIDC_DEFAULT_RATE_LIMIT=60
JWKS_CACHE_TTL=300

# KeyDB
KEYDB_URL=redis://keydb:6379

# S3
S3_BUCKET=my-gateway-logs
S3_PREFIX=logs
AWS_ACCESS_KEY_ID=your-key-id
AWS_SECRET_ACCESS_KEY=your-secret
AWS_REGION=us-east-1
# AWS_ENDPOINT_URL=https://account.r2.cloudflarestorage.com  # for R2/MinIO

# Storage
LOG_DIR=/data/logs
S3_SYNC_INTERVAL=300

# Server
PORT=8000
CONFIG_PATH=/app/config.yaml
```

- [ ] **Step 5: Create all empty __init__.py files**

```bash
touch app/__init__.py \
      app/middleware/__init__.py \
      app/routes/__init__.py \
      app/callbacks/__init__.py \
      app/workers/__init__.py
```

- [ ] **Step 6: Install dev dependencies**

```bash
pip install -r requirements.txt -r requirements-dev.txt
```

Expected: all packages install without errors.

- [ ] **Step 7: Create tests/conftest.py**

```python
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
```

- [ ] **Step 8: Verify pytest discovers tests (no failures yet)**

```bash
pytest --collect-only
```

Expected: `no tests ran` — collection succeeds, no import errors.

- [ ] **Step 9: Commit**

```bash
git init
git add .
git commit -m "chore: project scaffolding, deps, pytest config"
```

---

## Task 2: Config Module

**Files:**
- Create: `app/config.py`
- Create: `tests/test_config.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_config.py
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
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_config.py -v
```

Expected: `ModuleNotFoundError: No module named 'app.config'`

- [ ] **Step 3: Implement app/config.py**

```python
from functools import lru_cache
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    oidc_issuer: str
    oidc_audience: str
    oidc_default_rate_limit: int = 60
    jwks_cache_ttl: int = 300

    keydb_url: str

    s3_bucket: str
    s3_prefix: str = "logs"
    aws_access_key_id: str
    aws_secret_access_key: str
    aws_region: str = "us-east-1"
    aws_endpoint_url: str | None = None

    log_dir: str = "/data/logs"
    s3_sync_interval: int = 300
    port: int = 8000
    config_path: str = "/app/config.yaml"

    model_config = {"env_file": ".env", "extra": "ignore"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_config.py -v
```

Expected: `3 passed`

- [ ] **Step 5: Commit**

```bash
git add app/config.py tests/test_config.py
git commit -m "feat: config module with pydantic-settings"
```

---

## Task 3: State Module

**Files:**
- Create: `app/state.py`

- [ ] **Step 1: Create app/state.py**

```python
import asyncio

# Shared lock used by both the logger callback (writes) and S3 sync worker (rotates).
# Both modules import this same object so they coordinate on the same lock instance.
log_file_lock: asyncio.Lock = asyncio.Lock()
```

- [ ] **Step 2: Verify import works**

```bash
python -c "from app.state import log_file_lock; import asyncio; print(type(log_file_lock))"
```

Expected: `<class '_asyncio.Lock'>`

- [ ] **Step 3: Commit**

```bash
git add app/state.py
git commit -m "feat: shared asyncio lock for log file coordination"
```

---

## Task 4: OIDC Middleware

**Files:**
- Create: `app/middleware/oidc.py`
- Create: `tests/test_oidc.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_oidc.py
import time
import pytest
import base64
from unittest.mock import AsyncMock, patch
from fastapi import FastAPI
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
    async def protected(request):
        from starlette.requests import Request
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
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_oidc.py -v
```

Expected: `ModuleNotFoundError: No module named 'app.middleware.oidc'`

- [ ] **Step 3: Implement app/middleware/oidc.py**

```python
import time
import httpx
from jose import jwt, jwk, JWTError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from app.config import get_settings

_jwks_cache: dict = {}
_jwks_fetched_at: float = 0.0


def _reset_cache() -> None:
    """Reset JWKS cache — used in tests."""
    global _jwks_cache, _jwks_fetched_at
    _jwks_cache = {}
    _jwks_fetched_at = 0.0


def _error(msg: str, code: int = 401) -> JSONResponse:
    return JSONResponse(
        {"error": {"message": msg, "type": "auth_error", "code": code}},
        status_code=code,
    )


async def _get_key(kid: str, issuer: str, ttl: int) -> dict | None:
    global _jwks_cache, _jwks_fetched_at

    if time.time() - _jwks_fetched_at > ttl or kid not in _jwks_cache:
        url = f"{issuer}/.well-known/jwks.json"
        async with httpx.AsyncClient() as client:
            resp = await client.get(url, timeout=10)
            resp.raise_for_status()
        keys = resp.json().get("keys", [])
        _jwks_cache = {k["kid"]: k for k in keys}
        _jwks_fetched_at = time.time()

    return _jwks_cache.get(kid)


class OIDCMiddleware(BaseHTTPMiddleware):
    _SKIP = {"/health"}

    async def dispatch(self, request: Request, call_next):
        if request.url.path in self._SKIP:
            return await call_next(request)

        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer "):
            return _error("Missing Bearer token")

        token = auth[7:]
        settings = get_settings()

        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid", "")
            jwk_data = await _get_key(kid, settings.oidc_issuer, settings.jwks_cache_ttl)
            if jwk_data is None:
                return _error("Unknown key ID")

            key = jwk.construct(jwk_data)
            payload = jwt.decode(
                token, key,
                algorithms=["RS256", "ES256"],
                audience=settings.oidc_audience,
                issuer=settings.oidc_issuer,
            )
        except JWTError as exc:
            return _error(str(exc))
        except Exception:
            return _error("Authentication failed")

        request.state.user_id = payload["sub"]
        request.state.rate_limit_rpm = payload.get(
            "rate_limit_rpm", settings.oidc_default_rate_limit
        )
        return await call_next(request)
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_oidc.py -v
```

Expected: `7 passed`

- [ ] **Step 5: Commit**

```bash
git add app/middleware/oidc.py tests/test_oidc.py
git commit -m "feat: OIDC middleware with JWKS cache and JWT validation"
```

---

## Task 5: Rate Limit Middleware

**Files:**
- Create: `app/middleware/rate_limit.py`
- Create: `tests/test_rate_limit.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_rate_limit.py
import pytest
from unittest.mock import AsyncMock, patch
from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import JSONResponse
from fastapi.testclient import TestClient


def _make_app(mock_redis_eval_return: int):
    """Build a test app with RateLimitMiddleware and a patched Redis eval."""
    with patch("app.middleware.rate_limit._redis_client") as mock_r:
        mock_r.eval = AsyncMock(return_value=mock_redis_eval_return)

        from app.middleware.rate_limit import RateLimitMiddleware
        app = FastAPI()
        app.add_middleware(RateLimitMiddleware)

        @app.get("/v1/test")
        async def endpoint(request: Request):
            return {"ok": True}

        @app.get("/health")
        async def health():
            return {"status": "ok"}

        return app, mock_r


@pytest.fixture(autouse=True)
def reset_redis_client():
    """Restore _redis_client to its original value after each test."""
    import app.middleware.rate_limit as rl
    original = rl._redis_client
    yield
    rl._redis_client = original  # cleanup runs after yield


def test_request_under_limit_passes():
    with patch("app.middleware.rate_limit._redis_client") as mock_r:
        mock_r.eval = AsyncMock(return_value=0)  # 0 = allowed
        from app.middleware.rate_limit import RateLimitMiddleware
        app = FastAPI()
        app.add_middleware(RateLimitMiddleware)

        @app.get("/v1/test")
        async def endpoint(request: Request):
            request.state.user_id = "user-123"
            request.state.rate_limit_rpm = 60
            return {"ok": True}

        with TestClient(app, raise_server_exceptions=False) as client:
            # Manually set state via a middleware shim
            pass

    # Use a simpler approach: inject state via a custom middleware
    import app.middleware.rate_limit as rl
    rl._redis_client = AsyncMock()
    rl._redis_client.eval = AsyncMock(return_value=0)

    app2 = FastAPI()

    from starlette.middleware.base import BaseHTTPMiddleware

    class InjectState(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user_id = "user-123"
            request.state.rate_limit_rpm = 60
            return await call_next(request)

    app2.add_middleware(rl.RateLimitMiddleware)
    app2.add_middleware(InjectState)

    @app2.get("/v1/test")
    async def ep2(request: Request):
        return {"ok": True}

    with TestClient(app2, raise_server_exceptions=False) as c:
        resp = c.get("/v1/test")
    assert resp.status_code == 200


def test_request_over_limit_returns_429():
    import app.middleware.rate_limit as rl
    rl._redis_client = AsyncMock()
    rl._redis_client.eval = AsyncMock(return_value=1)  # 1 = over limit

    from starlette.middleware.base import BaseHTTPMiddleware

    app = FastAPI()

    class InjectState(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user_id = "user-123"
            request.state.rate_limit_rpm = 60
            return await call_next(request)

    app.add_middleware(rl.RateLimitMiddleware)
    app.add_middleware(InjectState)

    @app.get("/v1/test")
    async def ep(request: Request):
        return {"ok": True}

    with TestClient(app, raise_server_exceptions=False) as c:
        resp = c.get("/v1/test")
    assert resp.status_code == 429
    assert resp.headers["retry-after"] == "60"


def test_health_skips_rate_limit():
    import app.middleware.rate_limit as rl
    rl._redis_client = AsyncMock()
    rl._redis_client.eval = AsyncMock(return_value=1)  # would block if checked

    app = FastAPI()
    app.add_middleware(rl.RateLimitMiddleware)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    with TestClient(app, raise_server_exceptions=False) as c:
        resp = c.get("/health")
    assert resp.status_code == 200


def test_keydb_unavailable_allows_request():
    import app.middleware.rate_limit as rl
    rl._redis_client = AsyncMock()
    rl._redis_client.eval = AsyncMock(side_effect=Exception("connection refused"))

    from starlette.middleware.base import BaseHTTPMiddleware

    app = FastAPI()

    class InjectState(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user_id = "user-123"
            request.state.rate_limit_rpm = 60
            return await call_next(request)

    app.add_middleware(rl.RateLimitMiddleware)
    app.add_middleware(InjectState)

    @app.get("/v1/test")
    async def ep(request: Request):
        return {"ok": True}

    with TestClient(app, raise_server_exceptions=False) as c:
        resp = c.get("/v1/test")
    assert resp.status_code == 200  # fail open
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_rate_limit.py -v
```

Expected: `ModuleNotFoundError: No module named 'app.middleware.rate_limit'`

- [ ] **Step 3: Implement app/middleware/rate_limit.py**

```python
import time
import uuid
import redis.asyncio as aioredis
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from app.config import get_settings

# Atomic Lua sliding-window: ZADD → trim old entries → count → EXPIRE
_LUA_SCRIPT = """
local key    = KEYS[1]
local now    = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit  = tonumber(ARGV[3])
local uid    = ARGV[4]
redis.call('ZADD', key, now, uid)
redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
local count = redis.call('ZCARD', key)
redis.call('EXPIRE', key, 65)
if count > limit then
  return 1
else
  return 0
end
"""

_redis_client = None


async def _get_redis():
    global _redis_client
    if _redis_client is None:
        settings = get_settings()
        _redis_client = aioredis.from_url(settings.keydb_url, decode_responses=True)
    return _redis_client


class RateLimitMiddleware(BaseHTTPMiddleware):
    _SKIP = {"/health"}

    async def dispatch(self, request: Request, call_next):
        if request.url.path in self._SKIP:
            return await call_next(request)

        user_id = getattr(request.state, "user_id", None)
        if user_id is None:
            return await call_next(request)

        rate_limit = getattr(request.state, "rate_limit_rpm", 60)
        now_ms = int(time.time() * 1000)
        req_uuid = str(uuid.uuid4())

        try:
            r = await _get_redis()
            result = await r.eval(
                _LUA_SCRIPT, 1,
                f"rl:{user_id}",
                now_ms, 60_000, rate_limit, req_uuid,
            )
            if result == 1:
                return JSONResponse(
                    {"error": {"message": "Rate limit exceeded",
                               "type": "rate_limit_error", "code": 429}},
                    status_code=429,
                    headers={"Retry-After": "60"},
                )
        except Exception:
            pass  # fail open — KeyDB unavailable should not block requests

        return await call_next(request)
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_rate_limit.py -v
```

Expected: `4 passed`

- [ ] **Step 5: Commit**

```bash
git add app/middleware/rate_limit.py tests/test_rate_limit.py
git commit -m "feat: KeyDB sliding-window rate limit middleware"
```

---

## Task 6: Proxy Routes

**Files:**
- Create: `app/routes/proxy.py`
- Create: `tests/test_proxy.py`
- Create: `config.yaml`

- [ ] **Step 1: Create config.yaml**

```yaml
models:
  - model_name: gpt-4o
    litellm_params:
      model: openai/gpt-4o
      api_key: env/OPENAI_API_KEY

  - model_name: claude-3-5-sonnet
    litellm_params:
      model: anthropic/claude-3-5-sonnet-20241022
      api_key: env/ANTHROPIC_API_KEY

  - model_name: llama3
    litellm_params:
      model: ollama/llama3
      api_base: http://ollama-host:11434

  - model_name: default
    litellm_params:
      model: openai/gpt-4o
      api_key: env/OPENAI_API_KEY
```

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_proxy.py
import pytest
import json
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request


SAMPLE_CONFIG = """
models:
  - model_name: test-model
    litellm_params:
      model: openai/gpt-4o-mini
      api_key: env/OPENAI_API_KEY
  - model_name: default
    litellm_params:
      model: openai/gpt-4o-mini
      api_key: env/OPENAI_API_KEY
"""


@pytest.fixture
def proxy_app(tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(SAMPLE_CONFIG)
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")

    from app.routes.proxy import router, load_model_config
    load_model_config(str(cfg))

    app = FastAPI()

    class InjectState(BaseHTTPMiddleware):
        async def dispatch(self, request, call_next):
            request.state.user_id = "user-test"
            request.state.rate_limit_rpm = 60
            return await call_next(request)

    app.add_middleware(InjectState)
    app.include_router(router)
    return app


@pytest.fixture
def client(proxy_app):
    with TestClient(proxy_app, raise_server_exceptions=False) as c:
        yield c


def _mock_chat_response():
    resp = MagicMock()
    resp.model_dump.return_value = {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "choices": [{"message": {"role": "assistant", "content": "Hello"}}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }
    return resp


def test_list_models(client):
    resp = client.get("/v1/models")
    assert resp.status_code == 200
    data = resp.json()
    assert data["object"] == "list"
    model_ids = [m["id"] for m in data["data"]]
    assert "test-model" in model_ids
    assert "default" in model_ids


def test_chat_completions_success(client):
    with patch("app.routes.proxy.litellm") as mock_litellm:
        mock_litellm.acompletion = AsyncMock(return_value=_mock_chat_response())
        resp = client.post("/v1/chat/completions", json={
            "model": "test-model",
            "messages": [{"role": "user", "content": "hi"}],
        })
    assert resp.status_code == 200
    assert resp.json()["object"] == "chat.completion"


def test_chat_completions_unknown_model_returns_404(client):
    resp = client.post("/v1/chat/completions", json={
        "model": "nonexistent",
        "messages": [{"role": "user", "content": "hi"}],
    })
    assert resp.status_code == 404


def test_chat_completions_upstream_rate_limit_returns_429(client):
    with patch("app.routes.proxy.litellm") as mock_litellm:
        from litellm.exceptions import RateLimitError
        mock_litellm.acompletion = AsyncMock(
            side_effect=RateLimitError("upstream 429", llm_provider="openai", model="gpt-4o-mini")
        )
        mock_litellm.RateLimitError = RateLimitError

        resp = client.post("/v1/chat/completions", json={
            "model": "test-model",
            "messages": [{"role": "user", "content": "hi"}],
        })
    assert resp.status_code == 429


def test_embeddings_success(client):
    mock_resp = MagicMock()
    mock_resp.model_dump.return_value = {
        "object": "list",
        "data": [{"object": "embedding", "embedding": [0.1, 0.2], "index": 0}],
    }
    with patch("app.routes.proxy.litellm") as mock_litellm:
        mock_litellm.aembedding = AsyncMock(return_value=mock_resp)
        resp = client.post("/v1/embeddings", json={
            "model": "test-model",
            "input": "hello world",
        })
    assert resp.status_code == 200


def test_model_alias_not_passed_to_litellm(client):
    """litellm receives the real model name, not the alias."""
    captured = {}

    async def capture(**kwargs):
        captured.update(kwargs)
        return _mock_chat_response()

    with patch("app.routes.proxy.litellm") as mock_litellm:
        mock_litellm.acompletion = capture
        client.post("/v1/chat/completions", json={
            "model": "test-model",
            "messages": [{"role": "user", "content": "hi"}],
        })
    assert captured.get("model") == "openai/gpt-4o-mini"


def test_env_api_key_is_resolved(client, monkeypatch):
    """api_key: env/OPENAI_API_KEY is resolved to the actual env var value."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-actual-key")
    captured = {}

    async def capture(**kwargs):
        captured.update(kwargs)
        return _mock_chat_response()

    with patch("app.routes.proxy.litellm") as mock_litellm:
        mock_litellm.acompletion = capture
        client.post("/v1/chat/completions", json={
            "model": "test-model",
            "messages": [{"role": "user", "content": "hi"}],
        })
    assert captured.get("api_key") == "sk-actual-key"
```

- [ ] **Step 3: Run tests to verify they fail**

```bash
pytest tests/test_proxy.py -v
```

Expected: `ModuleNotFoundError: No module named 'app.routes.proxy'`

- [ ] **Step 4: Implement app/routes/proxy.py**

```python
import os
import uuid
import yaml
import litellm
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse, JSONResponse
import json

router = APIRouter()
_model_map: dict[str, dict] = {}


def load_model_config(config_path: str) -> None:
    global _model_map
    with open(config_path) as f:
        config = yaml.safe_load(f)
    _model_map = {m["model_name"]: m["litellm_params"]
                  for m in config.get("models", [])}


def _resolve_env(val: str) -> str:
    """Resolve 'env/VAR_NAME' to the actual environment variable value."""
    if isinstance(val, str) and val.startswith("env/"):
        return os.environ.get(val[4:], "")
    return val


def _get_model_params(model_alias: str) -> dict:
    params = _model_map.get(model_alias) or _model_map.get("default")
    if params is None:
        raise HTTPException(
            status_code=404,
            detail={"error": {"message": f"Model '{model_alias}' not found",
                               "type": "not_found_error", "code": 404}},
        )
    return params


def _build_params(body: dict, model_alias: str, user_id: str,
                  request_id: str) -> dict:
    config = _get_model_params(model_alias)
    params = {k: v for k, v in body.items() if k != "model"}
    params["model"] = config["model"]
    params["metadata"] = {
        "request_id": request_id,
        "user_id": user_id,
        "model_alias": model_alias,
    }
    if "api_key" in config:
        params["api_key"] = _resolve_env(config["api_key"])
    if "api_base" in config:
        params["api_base"] = config["api_base"]
    return params


_LITELLM_ERROR_MAP = {
    "AuthenticationError": 401,
    "RateLimitError": 429,
    "NotFoundError": 404,
    "ServiceUnavailableError": 503,
    "Timeout": 503,
}


def _handle_error(exc: Exception) -> JSONResponse:
    type_name = type(exc).__name__
    status = _LITELLM_ERROR_MAP.get(type_name, 500)
    return JSONResponse(
        {"error": {"message": str(exc), "type": type_name, "code": status}},
        status_code=status,
    )


@router.get("/v1/models")
async def list_models():
    return {
        "object": "list",
        "data": [{"id": name, "object": "model", "owned_by": "gateway"}
                 for name in _model_map],
    }


@router.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body = await request.json()
    params = _build_params(
        body,
        model_alias=body.get("model", "default"),
        user_id=request.state.user_id,
        request_id=str(uuid.uuid4()),
    )
    try:
        if body.get("stream"):
            async def generate():
                response = await litellm.acompletion(**params)
                async for chunk in response:
                    yield f"data: {json.dumps(chunk.model_dump())}\n\n"
                yield "data: [DONE]\n\n"
            return StreamingResponse(generate(), media_type="text/event-stream")
        response = await litellm.acompletion(**params)
        return JSONResponse(response.model_dump())
    except Exception as exc:
        return _handle_error(exc)


@router.post("/v1/completions")
async def completions(request: Request):
    body = await request.json()
    params = _build_params(
        body,
        model_alias=body.get("model", "default"),
        user_id=request.state.user_id,
        request_id=str(uuid.uuid4()),
    )
    try:
        response = await litellm.atext_completion(**params)
        return JSONResponse(response.model_dump())
    except Exception as exc:
        return _handle_error(exc)


@router.post("/v1/embeddings")
async def embeddings(request: Request):
    body = await request.json()
    params = _build_params(
        body,
        model_alias=body.get("model", "default"),
        user_id=request.state.user_id,
        request_id=str(uuid.uuid4()),
    )
    try:
        response = await litellm.aembedding(**params)
        return JSONResponse(response.model_dump())
    except Exception as exc:
        return _handle_error(exc)
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
pytest tests/test_proxy.py -v
```

Expected: `7 passed`

- [ ] **Step 6: Commit**

```bash
git add app/routes/proxy.py tests/test_proxy.py config.yaml
git commit -m "feat: OpenAI-compatible proxy routes with model config"
```

---

## Task 7: Logger Callback

**Files:**
- Create: `app/callbacks/logger.py`
- Create: `tests/test_logger.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_logger.py
import json
import asyncio
import pytest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch


def _make_kwargs(status="success", stream=False):
    return {
        "model": "openai/gpt-4o-mini",
        "stream": stream,
        "litellm_params": {
            "metadata": {
                "request_id": "req-abc",
                "user_id": "user-123",
                "model_alias": "test-model",
            }
        },
        "exception": None if status == "success" else Exception("upstream error"),
    }


def _make_response():
    resp = MagicMock()
    resp.usage = MagicMock(
        prompt_tokens=10, completion_tokens=5, total_tokens=15
    )
    return resp


@pytest.fixture
def log_dir(tmp_path):
    d = tmp_path / "logs"
    d.mkdir()
    return d


@pytest.fixture(autouse=True)
def reset_lock():
    import app.state as state
    state.log_file_lock = asyncio.Lock()


@pytest.mark.asyncio
async def test_success_event_writes_jsonl(log_dir, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(log_dir))
    from app.config import get_settings
    get_settings.cache_clear()

    with patch("app.callbacks.logger.litellm") as mock_litellm:
        mock_litellm.completion_cost.return_value = 0.00025

        from app.callbacks.logger import JSONLLogger
        logger = JSONLLogger()

        start = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        end = datetime(2026, 1, 1, 12, 0, 1, tzinfo=timezone.utc)

        await logger.async_log_success_event(
            _make_kwargs(), _make_response(), start, end
        )

    log_file = log_dir / "usage.jsonl"
    assert log_file.exists()
    record = json.loads(log_file.read_text().strip())

    assert record["request_id"] == "req-abc"
    assert record["user_id"] == "user-123"
    assert record["model_alias"] == "test-model"
    assert record["model_actual"] == "openai/gpt-4o-mini"
    assert record["input_tokens"] == 10
    assert record["output_tokens"] == 5
    assert record["total_tokens"] == 15
    assert record["cost_usd"] == 0.00025
    assert record["latency_ms"] == 1000
    assert record["status"] == "success"
    assert record["error"] is None
    assert record["stream"] is False
    assert "hostname" in record


@pytest.mark.asyncio
async def test_failure_event_writes_error_field(log_dir, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(log_dir))
    from app.config import get_settings
    get_settings.cache_clear()

    with patch("app.callbacks.logger.litellm") as mock_litellm:
        mock_litellm.completion_cost.return_value = 0.0

        from app.callbacks.logger import JSONLLogger
        logger = JSONLLogger()

        start = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        end = datetime(2026, 1, 1, 12, 0, 1, tzinfo=timezone.utc)

        await logger.async_log_failure_event(
            _make_kwargs(status="failure"), None, start, end
        )

    record = json.loads((log_dir / "usage.jsonl").read_text().strip())
    assert record["status"] == "failure"
    assert "upstream error" in record["error"]


@pytest.mark.asyncio
async def test_concurrent_writes_do_not_corrupt(log_dir, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(log_dir))
    from app.config import get_settings
    get_settings.cache_clear()

    with patch("app.callbacks.logger.litellm") as mock_litellm:
        mock_litellm.completion_cost.return_value = 0.0
        from app.callbacks.logger import JSONLLogger
        logger = JSONLLogger()

        start = datetime(2026, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        end = datetime(2026, 1, 1, 12, 0, 1, tzinfo=timezone.utc)

        await asyncio.gather(*[
            logger.async_log_success_event(_make_kwargs(), _make_response(), start, end)
            for _ in range(10)
        ])

    lines = (log_dir / "usage.jsonl").read_text().strip().splitlines()
    assert len(lines) == 10
    for line in lines:
        json.loads(line)  # each line must be valid JSON
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_logger.py -v
```

Expected: `ModuleNotFoundError: No module named 'app.callbacks.logger'`

- [ ] **Step 3: Implement app/callbacks/logger.py**

```python
import json
import socket
import litellm
from datetime import datetime, timezone
from pathlib import Path
from litellm.integrations.custom_logger import CustomLogger
from app.config import get_settings
from app.state import log_file_lock

_HOSTNAME = socket.gethostname()


class JSONLLogger(CustomLogger):
    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        await self._write(kwargs, response_obj, start_time, end_time, "success")

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        await self._write(kwargs, response_obj, start_time, end_time, "failure")

    async def _write(self, kwargs, response_obj, start_time, end_time, status: str):
        settings = get_settings()
        metadata = kwargs.get("litellm_params", {}).get("metadata", {})
        usage = getattr(response_obj, "usage", None) if response_obj else None

        try:
            cost = litellm.completion_cost(completion_response=response_obj) \
                if response_obj else 0.0
        except Exception:
            cost = 0.0

        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "request_id": metadata.get("request_id", ""),
            "user_id": metadata.get("user_id", ""),
            "model_alias": metadata.get("model_alias", ""),
            "model_actual": kwargs.get("model", ""),
            "input_tokens": getattr(usage, "prompt_tokens", 0) if usage else 0,
            "output_tokens": getattr(usage, "completion_tokens", 0) if usage else 0,
            "total_tokens": getattr(usage, "total_tokens", 0) if usage else 0,
            "cost_usd": cost,
            "latency_ms": int((end_time - start_time).total_seconds() * 1000),
            "status": status,
            "error": str(kwargs.get("exception")) if kwargs.get("exception") else None,
            "stream": kwargs.get("stream", False),
            "hostname": _HOSTNAME,
        }

        log_path = Path(settings.log_dir) / "usage.jsonl"
        log_path.parent.mkdir(parents=True, exist_ok=True)

        async with log_file_lock:
            with open(log_path, "a") as f:
                f.write(json.dumps(record) + "\n")
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_logger.py -v
```

Expected: `3 passed`

- [ ] **Step 5: Commit**

```bash
git add app/callbacks/logger.py tests/test_logger.py
git commit -m "feat: JSONL logger callback with async-safe file writes"
```

---

## Task 8: S3 Sync Worker

**Files:**
- Create: `app/workers/s3_sync.py`
- Create: `tests/test_s3_sync.py`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_s3_sync.py
import asyncio
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch


@pytest.fixture(autouse=True)
def reset_lock():
    import app.state as state
    state.log_file_lock = asyncio.Lock()


@pytest.fixture
def log_dir(tmp_path):
    d = tmp_path / "logs"
    d.mkdir()
    return d


def _make_s3_mock():
    """Return a mock aioboto3 session whose S3 client upload_file succeeds."""
    mock_s3 = AsyncMock()
    mock_s3.__aenter__ = AsyncMock(return_value=mock_s3)
    mock_s3.__aexit__ = AsyncMock(return_value=False)
    mock_s3.upload_file = AsyncMock()

    mock_session = MagicMock()
    mock_session.client.return_value = mock_s3
    return mock_session, mock_s3


@pytest.mark.asyncio
async def test_rotate_and_sync_uploads_and_deletes(log_dir, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(log_dir))
    from app.config import get_settings
    get_settings.cache_clear()

    log_file = log_dir / "usage.jsonl"
    log_file.write_text('{"event": "test"}\n')

    mock_session, mock_s3 = _make_s3_mock()

    with patch("app.workers.s3_sync.aioboto3.Session", return_value=mock_session):
        from app.workers.s3_sync import rotate_and_sync
        await rotate_and_sync(get_settings())

    mock_s3.upload_file.assert_called_once()
    call_args = mock_s3.upload_file.call_args
    assert "test-bucket" in call_args.args
    assert not log_file.exists()
    rotated_files = list(log_dir.glob("usage-*.jsonl"))
    assert len(rotated_files) == 0  # deleted after upload


@pytest.mark.asyncio
async def test_rotate_and_sync_skips_empty_file(log_dir, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(log_dir))
    from app.config import get_settings
    get_settings.cache_clear()

    (log_dir / "usage.jsonl").write_text("")

    mock_session, mock_s3 = _make_s3_mock()
    with patch("app.workers.s3_sync.aioboto3.Session", return_value=mock_session):
        from app.workers.s3_sync import rotate_and_sync
        await rotate_and_sync(get_settings())

    mock_s3.upload_file.assert_not_called()


@pytest.mark.asyncio
async def test_rotate_and_sync_retains_file_on_upload_failure(log_dir, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(log_dir))
    from app.config import get_settings
    get_settings.cache_clear()

    log_file = log_dir / "usage.jsonl"
    log_file.write_text('{"event": "test"}\n')

    mock_session, mock_s3 = _make_s3_mock()
    mock_s3.upload_file = AsyncMock(side_effect=Exception("S3 error"))

    with patch("app.workers.s3_sync.aioboto3.Session", return_value=mock_session):
        from app.workers.s3_sync import rotate_and_sync
        await rotate_and_sync(get_settings())

    rotated_files = list(log_dir.glob("usage-*.jsonl"))
    assert len(rotated_files) == 1  # retained for retry next cycle


@pytest.mark.asyncio
async def test_sync_pending_files_uploads_rotated_files(log_dir, monkeypatch):
    monkeypatch.setenv("LOG_DIR", str(log_dir))
    from app.config import get_settings
    get_settings.cache_clear()

    (log_dir / "usage-20260101T120000Z-host1.jsonl").write_text('{"a": 1}\n')
    (log_dir / "usage-20260101T120500Z-host1.jsonl").write_text('{"b": 2}\n')

    mock_session, mock_s3 = _make_s3_mock()
    with patch("app.workers.s3_sync.aioboto3.Session", return_value=mock_session):
        from app.workers.s3_sync import sync_pending_files
        await sync_pending_files(get_settings())

    assert mock_s3.upload_file.call_count == 2
    remaining = list(log_dir.glob("usage-*.jsonl"))
    assert len(remaining) == 0
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_s3_sync.py -v
```

Expected: `ModuleNotFoundError: No module named 'app.workers.s3_sync'`

- [ ] **Step 3: Implement app/workers/s3_sync.py**

```python
import asyncio
import socket
import aioboto3
from datetime import datetime, timezone
from pathlib import Path
from app.config import get_settings as _get_settings
from app.state import log_file_lock

_HOSTNAME = socket.gethostname()


async def _upload(path: Path, settings) -> bool:
    kwargs = dict(
        aws_access_key_id=settings.aws_access_key_id,
        aws_secret_access_key=settings.aws_secret_access_key,
        region_name=settings.aws_region,
    )
    if settings.aws_endpoint_url:
        kwargs["endpoint_url"] = settings.aws_endpoint_url

    now = datetime.now(timezone.utc)
    key = (f"{settings.s3_prefix}/{now.year:04d}/{now.month:02d}/{now.day:02d}"
           f"/{path.name}")
    try:
        session = aioboto3.Session()
        async with session.client("s3", **kwargs) as s3:
            await s3.upload_file(str(path), settings.s3_bucket, key)
        return True
    except Exception as exc:
        print(f"[s3_sync] upload failed for {path.name}: {exc}")
        return False


async def sync_pending_files(settings) -> None:
    log_dir = Path(settings.log_dir)
    if not log_dir.exists():
        return
    for path in sorted(log_dir.glob("usage-*.jsonl")):
        if await _upload(path, settings):
            path.unlink()


async def rotate_and_sync(settings) -> None:
    log_path = Path(settings.log_dir) / "usage.jsonl"
    rotated = None

    async with log_file_lock:
        if not log_path.exists() or log_path.stat().st_size == 0:
            return
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        rotated = log_path.parent / f"usage-{ts}-{_HOSTNAME}.jsonl"
        log_path.rename(rotated)

    if rotated and await _upload(rotated, settings):
        rotated.unlink()


async def s3_sync_worker() -> None:
    settings = _get_settings()
    await sync_pending_files(settings)
    while True:
        await asyncio.sleep(settings.s3_sync_interval)
        await rotate_and_sync(settings)
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
pytest tests/test_s3_sync.py -v
```

Expected: `4 passed`

- [ ] **Step 5: Commit**

```bash
git add app/workers/s3_sync.py tests/test_s3_sync.py
git commit -m "feat: async S3 sync worker with file rotation"
```

---

## Task 9: Main App

**Files:**
- Create: `app/main.py`

- [ ] **Step 1: Write the failing test**

```python
# Add to tests/test_proxy.py — append this test at the bottom

def test_health_endpoint_no_auth(tmp_path, monkeypatch):
    """Health endpoint must work without any Authorization header."""
    cfg = tmp_path / "config.yaml"
    cfg.write_text("models: []\n")
    monkeypatch.setenv("CONFIG_PATH", str(cfg))
    from app.config import get_settings
    get_settings.cache_clear()

    from app.main import app
    from fastapi.testclient import TestClient

    with TestClient(app, raise_server_exceptions=False) as c:
        resp = c.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
```

- [ ] **Step 2: Run the new test to verify it fails**

```bash
pytest tests/test_proxy.py::test_health_endpoint_no_auth -v
```

Expected: `ModuleNotFoundError: No module named 'app.main'`

- [ ] **Step 3: Implement app/main.py**

```python
import asyncio
import litellm
from contextlib import asynccontextmanager
from fastapi import FastAPI
from starlette.requests import Request
from starlette.responses import JSONResponse
from app.config import get_settings
from app.middleware.oidc import OIDCMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.routes.proxy import router as proxy_router, load_model_config
from app.callbacks.logger import JSONLLogger
from app.workers.s3_sync import s3_sync_worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    load_model_config(settings.config_path)
    litellm.callbacks = [JSONLLogger()]
    task = asyncio.create_task(s3_sync_worker())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass


app = FastAPI(
    title="LiteLLM Gateway",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
)

# Middleware order: add_middleware wraps in reverse, so OIDCMiddleware
# runs first (outermost), then RateLimitMiddleware.
app.add_middleware(RateLimitMiddleware)
app.add_middleware(OIDCMiddleware)

app.include_router(proxy_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
```

- [ ] **Step 4: Run all tests**

```bash
pytest -v
```

Expected: all tests pass. Note: the health test that imports `app.main` may see a startup warning about missing `config.yaml` — this is expected in the test environment since `load_model_config` is called during lifespan (not at import time).

- [ ] **Step 5: Commit**

```bash
git add app/main.py tests/test_proxy.py
git commit -m "feat: main FastAPI app wiring middleware, routes, callbacks, S3 worker"
```

---

## Task 10: Docker & Deployment

**Files:**
- Create: `Dockerfile`
- Create: `docker-compose.yml`

- [ ] **Step 1: Create Dockerfile**

```dockerfile
# ── Stage 1: builder ────────────────────────────────────────────────────────
FROM python:3.11-slim AS builder

WORKDIR /build
COPY requirements.txt .
RUN pip install --prefix=/install --no-cache-dir -r requirements.txt

# ── Stage 2: runtime ────────────────────────────────────────────────────────
FROM python:3.11-slim

# Copy installed packages from builder
COPY --from=builder /install /usr/local

# Non-root user
RUN useradd -u 1000 -m -s /bin/bash gateway

WORKDIR /app
COPY app/ ./app/

RUN mkdir -p /data/logs && chown gateway:gateway /data/logs

USER gateway

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
```

- [ ] **Step 2: Create docker-compose.yml**

```yaml
version: "3.9"

services:
  gateway:
    build: .
    ports:
      - "8000:8000"
    volumes:
      - ./config.yaml:/app/config.yaml:ro
      - logs:/data/logs
    env_file: .env
    depends_on:
      keydb:
        condition: service_started
    restart: unless-stopped
    mem_limit: 512m

  keydb:
    image: eqalpha/keydb:latest
    command: >
      keydb-server
      --maxmemory 32mb
      --maxmemory-policy allkeys-lru
      --save ""
      --appendonly no
    restart: unless-stopped
    mem_limit: 64m

volumes:
  logs:
```

- [ ] **Step 3: Verify the Docker build succeeds**

```bash
docker build --platform linux/arm64 -t lite-llm-gateway:local .
```

Expected: build completes without errors. The `--platform linux/arm64` flag tests the ARM64 target image locally (requires Docker buildx with QEMU or running on an ARM64 host).

- [ ] **Step 4: Smoke test the container**

```bash
cp .env.example .env
# Edit .env with real values for at least OIDC_ISSUER, OIDC_AUDIENCE, S3_BUCKET, AWS_*

docker compose up -d
sleep 5
curl -s http://localhost:8000/health
```

Expected: `{"status":"ok"}`

- [ ] **Step 5: Verify memory usage is within budget**

```bash
docker stats --no-stream
```

Expected: `gateway` container RSS < 300MB, `keydb` container RSS < 32MB.

- [ ] **Step 6: Commit**

```bash
git add Dockerfile docker-compose.yml
git commit -m "feat: multi-stage ARM64 Dockerfile and Docker Compose deployment"
```

---

## Final Check

Run the full test suite one last time before shipping:

```bash
pytest -v --tb=short
```

Expected: all tests pass with no warnings about missing fixtures or undefined names.
