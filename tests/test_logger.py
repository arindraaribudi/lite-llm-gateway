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
