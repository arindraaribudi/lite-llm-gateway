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
