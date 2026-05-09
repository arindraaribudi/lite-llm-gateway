import re
import time
import httpx
from jose import jwt, jwk, JWTError
from urllib.parse import urlparse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from app.config import get_settings
from app import acl

_UA_VERSION_RE = re.compile(r"claude-cli/(\S+)")


def _parse_client_version(user_agent: str) -> str:
    m = _UA_VERSION_RE.search(user_agent)
    return m.group(1) if m else ""


def _org_from_issuer(issuer: str) -> str:
    try:
        url = issuer if issuer.startswith(("http://", "https://")) else f"https://{issuer}"
        host = urlparse(url).hostname or ""
        h = host.lower()
        if h.endswith(".okta.com") or h == "okta.com":
            return "okta"
        if h.endswith(".auth0.com") or h == "auth0.com":
            return "auth0"
        if h.endswith(".microsoftonline.com") or h == "microsoftonline.com":
            return "azure"
        return h
    except Exception:
        return ""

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
        settings = get_settings()
        url = settings.oidc_jwks_uri or f"{issuer}/.well-known/jwks.json"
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
        if request.url.path in self._SKIP or request.method == "OPTIONS":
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
                options={"verify_at_hash": False},
            )
        except JWTError as exc:
            return _error(str(exc))
        except Exception:
            return _error("Authentication failed")

        # Real client IP: prefer X-Forwarded-For (first entry), then X-Real-IP, then direct
        forwarded_for = request.headers.get("X-Forwarded-For", "")
        if forwarded_for:
            request.state.client_ip = forwarded_for.split(",")[0].strip()
        else:
            request.state.client_ip = (
                request.headers.get("X-Real-IP")
                or (request.client.host if request.client else "")
            )

        # Use email as user identity when available, fall back to sub
        request.state.user_id = payload.get("email") or payload["sub"]

        # Claude Code telemetry headers
        request.state.session_id = request.headers.get("x-claude-code-session-id", "")
        request.state.host_arch = request.headers.get("x-stainless-arch", "")
        request.state.os_type = request.headers.get("x-stainless-os", "")
        request.state.service_version = _parse_client_version(
            request.headers.get("user-agent", "")
        )
        request.state.terminal_type = request.headers.get("x-app", "")

        # Extra JWT claims for user attribution (mirrors otel_helper pattern)
        request.state.department = (
            payload.get("department") or payload.get("dept") or payload.get("division") or ""
        )
        request.state.team = (
            payload.get("team") or payload.get("team_id") or payload.get("group") or ""
        )
        request.state.cost_center = (
            payload.get("cost_center") or payload.get("costCenter") or payload.get("cost_code") or ""
        )
        request.state.location = (
            payload.get("location") or payload.get("office_location") or payload.get("office") or ""
        )
        request.state.user_role = (
            payload.get("role") or payload.get("job_title") or payload.get("title") or ""
        )
        request.state.organization_id = _org_from_issuer(payload.get("iss", ""))

        # Extract roles from realm_access and/or groups claim
        roles: list[str] = (
            payload.get("realm_access", {}).get("roles", [])
            + payload.get("groups", [])
        )
        request.state.roles = roles

        # Per-role rate limit from config; JWT claim overrides if present
        request.state.rate_limit_rpm = payload.get(
            "rate_limit_rpm",
            acl.rate_limit_for_roles(roles, settings.oidc_default_rate_limit),
        )
        return await call_next(request)
