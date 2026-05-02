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
