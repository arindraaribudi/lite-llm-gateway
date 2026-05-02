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
