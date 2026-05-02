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
