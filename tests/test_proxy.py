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
