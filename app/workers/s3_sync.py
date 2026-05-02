import asyncio
import socket
import aioboto3
from datetime import datetime, timezone
from pathlib import Path
from app.config import get_settings as _get_settings
import app.state as state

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

    async with state.log_file_lock:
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
