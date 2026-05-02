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
