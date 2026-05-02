import os
import uuid
import yaml
import litellm
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse, JSONResponse
import json

router = APIRouter()
_model_map: dict[str, dict] = {}


def load_model_config(config_path: str) -> None:
    global _model_map
    with open(config_path) as f:
        config = yaml.safe_load(f)
    _model_map = {m["model_name"]: m["litellm_params"]
                  for m in config.get("models", [])}


def _resolve_env(val: str) -> str:
    """Resolve 'env/VAR_NAME' to the actual environment variable value."""
    if isinstance(val, str) and val.startswith("env/"):
        return os.environ.get(val[4:], "")
    return val


def _get_model_params(model_alias: str) -> dict:
    # If the requested model exists, use it
    if model_alias in _model_map:
        return _model_map[model_alias]
    # Otherwise raise 404 - no fallback
    raise HTTPException(
        status_code=404,
        detail={"error": {"message": f"Model '{model_alias}' not found",
                           "type": "not_found_error", "code": 404}},
    )


def _build_params(body: dict, model_alias: str, user_id: str,
                  request_id: str) -> dict:
    config = _get_model_params(model_alias)
    params = {k: v for k, v in body.items() if k != "model"}
    params["model"] = config["model"]
    params["metadata"] = {
        "request_id": request_id,
        "user_id": user_id,
        "model_alias": model_alias,
    }
    if "api_key" in config:
        params["api_key"] = _resolve_env(config["api_key"])
    if "api_base" in config:
        params["api_base"] = config["api_base"]
    return params


_LITELLM_ERROR_MAP = {
    "AuthenticationError": 401,
    "RateLimitError": 429,
    "NotFoundError": 404,
    "ServiceUnavailableError": 503,
    "Timeout": 503,
}


def _handle_error(exc: Exception) -> JSONResponse:
    # If it's an HTTPException from FastAPI, return it directly
    if isinstance(exc, HTTPException):
        return JSONResponse(
            {"error": {"message": exc.detail.get("error", {}).get("message", str(exc)) if isinstance(exc.detail, dict) else str(exc)}},
            status_code=exc.status_code,
        )
    type_name = type(exc).__name__
    status = _LITELLM_ERROR_MAP.get(type_name, 500)
    return JSONResponse(
        {"error": {"message": str(exc), "type": type_name, "code": status}},
        status_code=status,
    )


@router.get("/v1/models")
async def list_models():
    return {
        "object": "list",
        "data": [{"id": name, "object": "model", "owned_by": "gateway"}
                 for name in _model_map],
    }


@router.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body = await request.json()
    params = _build_params(
        body,
        model_alias=body.get("model", "default"),
        user_id=request.state.user_id,
        request_id=str(uuid.uuid4()),
    )
    try:
        if body.get("stream"):
            async def generate():
                response = await litellm.acompletion(**params)
                async for chunk in response:
                    yield f"data: {json.dumps(chunk.model_dump())}\n\n"
                yield "data: [DONE]\n\n"
            return StreamingResponse(generate(), media_type="text/event-stream")
        response = await litellm.acompletion(**params)
        return JSONResponse(response.model_dump())
    except Exception as exc:
        return _handle_error(exc)


@router.post("/v1/completions")
async def completions(request: Request):
    body = await request.json()
    params = _build_params(
        body,
        model_alias=body.get("model", "default"),
        user_id=request.state.user_id,
        request_id=str(uuid.uuid4()),
    )
    try:
        response = await litellm.atext_completion(**params)
        return JSONResponse(response.model_dump())
    except Exception as exc:
        return _handle_error(exc)


@router.post("/v1/embeddings")
async def embeddings(request: Request):
    body = await request.json()
    params = _build_params(
        body,
        model_alias=body.get("model", "default"),
        user_id=request.state.user_id,
        request_id=str(uuid.uuid4()),
    )
    try:
        response = await litellm.aembedding(**params)
        return JSONResponse(response.model_dump())
    except Exception as exc:
        return _handle_error(exc)
