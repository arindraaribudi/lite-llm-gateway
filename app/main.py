import asyncio
import logging
import os
from app.logging_config import configure_logging

configure_logging(level=os.environ.get("LOG_LEVEL", "INFO").upper())

import litellm
from contextlib import asynccontextmanager
from urllib.parse import urlparse
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from app.config import get_settings
from app.middleware.oidc import OIDCMiddleware
from app.middleware.rate_limit import RateLimitMiddleware
from app.routes.proxy import router as proxy_router, load_model_config
from app.callbacks.logger import JSONLLogger
from app.workers.s3_sync import s3_sync_worker


async def _resolve_aws_account_id(settings) -> None:
    if settings.aws_account_id:
        return
    try:
        import aioboto3
        session = aioboto3.Session()
        async with session.client(
            "sts",
            region_name=settings.aws_region,
            endpoint_url=settings.aws_endpoint_url or None,
        ) as sts:
            identity = await sts.get_caller_identity()
            settings.aws_account_id = identity["Account"]
    except Exception as exc:
        logging.getLogger(__name__).warning("Could not resolve AWS account ID: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    await _resolve_aws_account_id(settings)
    load_model_config(settings.config_path)
    litellm.drop_params = True
    litellm.set_verbose = settings.log_level.upper() == "DEBUG"
    litellm.callbacks = [JSONLLogger()]

    parsed = urlparse(settings.keydb_url)
    litellm.cache = litellm.Cache(
        type="redis",
        host=parsed.hostname,
        port=parsed.port or 6379,
        password=parsed.password,
    )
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

# Middleware order: add_middleware wraps in reverse, so outermost is last added.
# Execution order: CORSMiddleware -> OIDCMiddleware -> RateLimitMiddleware
app.add_middleware(RateLimitMiddleware)
app.add_middleware(OIDCMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(proxy_router)


@app.get("/health")
async def health():
    return {"status": "ok"}
