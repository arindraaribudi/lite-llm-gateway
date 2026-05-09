import logging
import os
import uuid
import yaml
import litellm
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse, JSONResponse
from app import acl
import json

logger = logging.getLogger(__name__)

router = APIRouter()
_model_map: dict[str, dict] = {}


def load_model_config(config_path: str) -> None:
    global _model_map
    with open(config_path) as f:
        config = yaml.safe_load(f)
    _model_map = {m["model_name"]: m["litellm_params"]
                  for m in config.get("models", [])}
    acl.configure(
        rate_limits=config.get("rate_limits", {}),
        model_allowed_roles={
            m["model_name"]: m["allowed_roles"]
            for m in config.get("models", [])
            if "allowed_roles" in m
        },
    )


def _check_model_access(model_alias: str, request: Request) -> None:
    roles = getattr(request.state, "roles", [])
    if not acl.model_allowed(model_alias, roles):
        raise HTTPException(
            status_code=403,
            detail={"error": {"message": f"Access to model '{model_alias}' is not allowed for your role",
                               "type": "permission_error", "code": 403}},
        )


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
                  request_id: str, client_ip: str = "",
                  otel_attrs: dict | None = None) -> dict:
    config = _get_model_params(model_alias)
    params = {k: v for k, v in body.items() if k != "model"}
    params["model"] = config["model"]
    params["metadata"] = {
        "request_id": request_id,
        "user_id": user_id,
        "model_alias": model_alias,
        "client_ip": client_ip,
        **(otel_attrs or {}),
    }
    if "api_key" in config:
        params["api_key"] = _resolve_env(config["api_key"])
    if "api_base" in config:
        params["api_base"] = config["api_base"]
    return params


def _otel_attrs(request: Request) -> dict:
    return {
        "session_id": getattr(request.state, "session_id", ""),
        "host_arch": getattr(request.state, "host_arch", ""),
        "os_type": getattr(request.state, "os_type", ""),
        "service_version": getattr(request.state, "service_version", ""),
        "terminal_type": getattr(request.state, "terminal_type", ""),
        "department": getattr(request.state, "department", ""),
        "team": getattr(request.state, "team", ""),
        "cost_center": getattr(request.state, "cost_center", ""),
        "location": getattr(request.state, "location", ""),
        "user_role": getattr(request.state, "user_role", ""),
        "organization_id": getattr(request.state, "organization_id", ""),
    }


_LITELLM_ERROR_MAP = {
    "AuthenticationError": 401,
    "RateLimitError": 429,
    "NotFoundError": 404,
    "ServiceUnavailableError": 503,
    "Timeout": 503,
}


def _log_error(exc: Exception, **ctx) -> None:
    """Log an exception with request context. 5xx → ERROR with traceback; 4xx → WARNING."""
    if isinstance(exc, HTTPException):
        return
    type_name = type(exc).__name__
    status = _LITELLM_ERROR_MAP.get(type_name, 500)
    ctx_str = " ".join(f"{k}={v}" for k, v in ctx.items())
    msg = "%s %s: %s"
    if status >= 500:
        logger.error(msg, ctx_str, type_name, exc, exc_info=True)
    else:
        logger.warning(msg, ctx_str, type_name, exc)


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


def _to_anthropic_response(response, model_alias: str, tool_name_map: dict | None = None) -> dict:
    choice = response.choices[0]
    msg = choice.message
    content = []
    if msg.content:
        content.append({"type": "text", "text": msg.content})
    if hasattr(msg, "tool_calls") and msg.tool_calls:
        for tc in msg.tool_calls:
            name = tc.function.name
            if tool_name_map and name in tool_name_map:
                name = tool_name_map[name]
            content.append({
                "type": "tool_use",
                "id": tc.id,
                "name": name,
                "input": json.loads(tc.function.arguments),
            })
    stop_reason = {
        "stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use",
    }.get(choice.finish_reason or "stop", "end_turn")
    usage = response.usage
    usage_dict = {
        "input_tokens": getattr(usage, "prompt_tokens", 0) or 0,
        "output_tokens": getattr(usage, "completion_tokens", 0) or 0,
    }
    cache_creation = getattr(usage, "cache_creation_input_tokens", None)
    cache_read = getattr(usage, "cache_read_input_tokens", None)
    if cache_creation:
        usage_dict["cache_creation_input_tokens"] = cache_creation
    if cache_read:
        usage_dict["cache_read_input_tokens"] = cache_read
    return {
        "id": response.id if str(response.id).startswith("msg_") else f"msg_{response.id}",
        "type": "message",
        "role": "assistant",
        "content": content,
        "model": model_alias,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": usage_dict,
    }


async def _stream_anthropic_messages(params: dict, model_alias: str, tool_name_map: dict | None = None):
    msg_id = f"msg_{uuid.uuid4().hex[:24]}"

    # Make a non-streaming backend call so the full response object is returned,
    # including cache_creation_input_tokens / cache_read_input_tokens in usage.
    # Streaming chunks from LiteLLM/Bedrock never carry cache token counts —
    # only the aggregated ModelResponse does.
    non_stream_params = {k: v for k, v in params.items() if k != "stream"}
    try:
        response = await litellm.acompletion(**non_stream_params)
    except Exception as exc:
        logger.error("stream error model=%s %s: %s", params.get("metadata", {}).get("model_alias", "?"),
                     type(exc).__name__, exc, exc_info=True)
        yield f"event: error\ndata: {json.dumps({'type':'error','error':{'type':'api_error','message':str(exc)}})}\n\n"
        return

    # Extract usage — cache tokens are now reliably present
    usage = getattr(response, "usage", None)
    input_tokens = getattr(usage, "prompt_tokens", 0) or 0
    output_tokens = getattr(usage, "completion_tokens", 0) or 0
    cache_creation_tokens = getattr(usage, "cache_creation_input_tokens", 0) or 0
    cache_read_tokens = getattr(usage, "cache_read_input_tokens", 0) or 0

    # Fallback token counts
    if input_tokens == 0:
        try:
            input_tokens = litellm.token_counter(model=params["model"], messages=params["messages"])
        except Exception:
            pass

    choice = response.choices[0]
    msg = choice.message
    stop_reason = {
        "stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use",
    }.get(choice.finish_reason or "stop", "end_turn")

    start_usage: dict = {"input_tokens": input_tokens, "output_tokens": 0}
    if cache_creation_tokens:
        start_usage["cache_creation_input_tokens"] = cache_creation_tokens
    if cache_read_tokens:
        start_usage["cache_read_input_tokens"] = cache_read_tokens

    yield f"event: message_start\ndata: {json.dumps({'type':'message_start','message':{'id':msg_id,'type':'message','role':'assistant','content':[],'model':model_alias,'stop_reason':None,'stop_sequence':None,'usage':start_usage}})}\n\n"
    yield f"event: content_block_start\ndata: {json.dumps({'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}})}\n\n"
    yield f"event: ping\ndata: {json.dumps({'type':'ping'})}\n\n"

    if msg.content:
        yield f"event: content_block_delta\ndata: {json.dumps({'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':msg.content}})}\n\n"

    if hasattr(msg, "tool_calls") and msg.tool_calls:
        for tc in msg.tool_calls:
            name = tc.function.name
            if tool_name_map and name in tool_name_map:
                name = tool_name_map[name]
            yield f"event: content_block_start\ndata: {json.dumps({'type':'content_block_start','index':1,'content_block':{'type':'tool_use','id':tc.id,'name':name,'input':{}}})}\n\n"
            yield f"event: content_block_delta\ndata: {json.dumps({'type':'content_block_delta','index':1,'delta':{'type':'input_json_delta','partial_json':tc.function.arguments}})}\n\n"
            yield f"event: content_block_stop\ndata: {json.dumps({'type':'content_block_stop','index':1})}\n\n"

    yield f"event: content_block_stop\ndata: {json.dumps({'type':'content_block_stop','index':0})}\n\n"
    yield f"event: message_delta\ndata: {json.dumps({'type':'message_delta','delta':{'stop_reason':stop_reason,'stop_sequence':None},'usage':{'output_tokens':output_tokens}})}\n\n"
    yield f"event: message_stop\ndata: {json.dumps({'type':'message_stop'})}\n\n"


_TOOL_NAME_MAX = 64


def _shorten_tool_names(tools: list) -> tuple[list, dict]:
    """Truncate tool names exceeding Bedrock's 64-char limit.

    Handles both Anthropic format (top-level "name") and OpenAI format
    (nested under "function.name"). Returns the sanitized tools list and
    a mapping of short→original names so responses can be restored.
    """
    import hashlib
    mapping: dict[str, str] = {}  # short_name -> original_name
    result = []
    seen: set[str] = set()
    for tool in tools:
        # Detect format and extract name + setter
        if "function" in tool and isinstance(tool["function"], dict):
            # OpenAI format
            name = tool["function"].get("name", "")
            def _make_tool(t, short_name):
                return {**t, "function": {**t["function"], "name": short_name}}
        else:
            # Anthropic format
            name = tool.get("name", "")
            def _make_tool(t, short_name):
                return {**t, "name": short_name}

        if len(name) <= _TOOL_NAME_MAX:
            result.append(tool)
            continue

        suffix = hashlib.md5(name.encode()).hexdigest()[:4]
        short = name[:59] + "_" + suffix
        while short in seen:
            suffix = hashlib.md5((name + short).encode()).hexdigest()[:4]
            short = name[:59] + "_" + suffix
        seen.add(short)
        mapping[short] = name
        result.append(_make_tool(tool, short))
    return result, mapping


def _apply_tool_name_mapping(msgs: list, mapping: dict) -> list:
    """Replace original tool names with short names in message content blocks."""
    if not mapping:
        return msgs
    reverse = {v: k for k, v in mapping.items()}
    result = []
    for m in msgs:
        content = m.get("content")
        if not isinstance(content, list):
            result.append(m)
            continue
        new_content = []
        for block in content:
            if block.get("type") == "tool_use" and block.get("name") in reverse:
                block = {**block, "name": reverse[block["name"]]}
            new_content.append(block)
        result.append({**m, "content": new_content})
    return result


def _normalize_anthropic_messages(body: dict) -> list:
    """Convert Anthropic messages+system into OpenAI-compatible messages for LiteLLM.

    Handles:
    - system prompt prepended as a system message
    - user messages with tool_result blocks → role=tool messages
    - assistant messages with tool_use blocks → tool_calls format
    - content block arrays with cache_control preserved as-is
    - plain content block arrays flattened to text
    """
    msgs = list(body.get("messages", []))
    system = body.get("system")
    if system:
        msgs = [{"role": "system", "content": system}] + msgs

    normalized = []
    for m in msgs:
        role = m.get("role")
        content = m.get("content")

        if not isinstance(content, list):
            normalized.append(m)
            continue

        has_cache = any(b.get("cache_control") for b in content if isinstance(b, dict))

        if role == "user":
            tool_results = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"]
            text_blocks = [b for b in content if isinstance(b, dict) and b.get("type") == "text"]

            if tool_results:
                # Convert each tool_result block to a role=tool message
                for tr in tool_results:
                    tr_content = tr.get("content", "")
                    if isinstance(tr_content, list):
                        tr_content = "".join(b.get("text", "") for b in tr_content if b.get("type") == "text")
                    normalized.append({
                        "role": "tool",
                        "tool_call_id": tr.get("tool_use_id", ""),
                        "content": tr_content or "",
                    })
                # Any accompanying text becomes a follow-up user message
                text = "".join(b.get("text", "") for b in text_blocks)
                if text:
                    normalized.append({"role": "user", "content": text})
            elif has_cache:
                normalized.append(m)
            else:
                text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
                normalized.append({**m, "content": text})

        elif role == "assistant":
            tool_uses = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
            text_blocks = [b for b in content if isinstance(b, dict) and b.get("type") == "text"]

            if tool_uses:
                # Convert to OpenAI assistant message with tool_calls
                text = "".join(b.get("text", "") for b in text_blocks)
                tool_calls = [
                    {
                        "id": tu.get("id", ""),
                        "type": "function",
                        "function": {
                            "name": tu.get("name", ""),
                            "arguments": json.dumps(tu.get("input", {})),
                        },
                    }
                    for tu in tool_uses
                ]
                normalized.append({"role": "assistant", "content": text, "tool_calls": tool_calls})
            elif has_cache:
                normalized.append(m)
            else:
                text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
                normalized.append({**m, "content": text})

        else:
            if has_cache:
                normalized.append(m)
            else:
                text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
                normalized.append({**m, "content": text})

    return normalized


def _convert_tools(tools: list) -> list:
    """Convert Anthropic tool definitions (input_schema) to OpenAI format (parameters)."""
    result = []
    for t in tools:
        if "input_schema" in t:
            result.append({
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t["input_schema"],
                },
            })
        else:
            result.append(t)
    return result


@router.post("/v1/messages/count_tokens")
async def count_tokens(request: Request):
    body = await request.json()
    model_alias = body.get("model", "default")
    _check_model_access(model_alias, request)
    config = _get_model_params(model_alias)
    messages = _normalize_anthropic_messages(body)
    try:
        count = litellm.token_counter(model=config["model"], messages=messages)
    except Exception:
        count = 0
    return JSONResponse({"input_tokens": count})


@router.post("/v1/messages")
async def messages(request: Request):
    body = await request.json()
    model_alias = body.get("model", "default")
    _check_model_access(model_alias, request)

    normalized = _normalize_anthropic_messages(body)
    litellm_body = {k: v for k, v in body.items() if k not in ("system", "messages")}
    litellm_body["messages"] = normalized
    if "stop_sequences" in litellm_body:
        litellm_body["stop"] = litellm_body.pop("stop_sequences")

    # Convert Anthropic tool definitions to OpenAI format
    if "tools" in litellm_body:
        litellm_body["tools"] = _convert_tools(litellm_body["tools"])

    # Convert Anthropic tool_choice to OpenAI format
    if "tool_choice" in litellm_body:
        tc = litellm_body["tool_choice"]
        if isinstance(tc, dict):
            if tc.get("type") == "auto":
                litellm_body["tool_choice"] = "auto"
            elif tc.get("type") == "any":
                litellm_body["tool_choice"] = "required"
            elif tc.get("type") == "tool" and "name" in tc:
                litellm_body["tool_choice"] = {"type": "function", "function": {"name": tc["name"]}}

    # Truncate tool names that exceed Bedrock's 64-char limit
    if "tools" in litellm_body:
        litellm_body["tools"], _tool_name_map = _shorten_tool_names(litellm_body["tools"])
    else:
        _tool_name_map = {}

    params = _build_params(
        litellm_body,
        model_alias=model_alias,
        user_id=request.state.user_id,
        request_id=str(uuid.uuid4()),
        client_ip=getattr(request.state, "client_ip", ""),
        otel_attrs=_otel_attrs(request),
    )
    try:
        if body.get("stream"):
            return StreamingResponse(
                _stream_anthropic_messages(params, model_alias, _tool_name_map),
                media_type="text/event-stream",
            )
        response = await litellm.acompletion(**params)
        return JSONResponse(_to_anthropic_response(response, model_alias, _tool_name_map))
    except Exception as exc:
        _log_error(exc, model=model_alias, user=getattr(request.state, "user_id", "?"))
        return _handle_error(exc)


@router.post("/v1/chat/completions")
async def chat_completions(request: Request):
    body = await request.json()
    model_alias = body.get("model", "default")
    _check_model_access(model_alias, request)
    params = _build_params(
        body,
        model_alias=model_alias,
        user_id=request.state.user_id,
        request_id=str(uuid.uuid4()),
        client_ip=getattr(request.state, "client_ip", ""),
        otel_attrs=_otel_attrs(request),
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
        _log_error(exc, model=model_alias, user=getattr(request.state, "user_id", "?"))
        return _handle_error(exc)


@router.post("/v1/completions")
async def completions(request: Request):
    body = await request.json()
    model_alias = body.get("model", "default")
    params = _build_params(
        body,
        model_alias=model_alias,
        user_id=request.state.user_id,
        request_id=str(uuid.uuid4()),
        client_ip=getattr(request.state, "client_ip", ""),
        otel_attrs=_otel_attrs(request),
    )
    try:
        response = await litellm.atext_completion(**params)
        return JSONResponse(response.model_dump())
    except Exception as exc:
        _log_error(exc, model=model_alias, user=getattr(request.state, "user_id", "?"))
        return _handle_error(exc)


@router.post("/v1/embeddings")
async def embeddings(request: Request):
    body = await request.json()
    model_alias = body.get("model", "default")
    params = _build_params(
        body,
        model_alias=model_alias,
        user_id=request.state.user_id,
        request_id=str(uuid.uuid4()),
        client_ip=getattr(request.state, "client_ip", ""),
        otel_attrs=_otel_attrs(request),
    )
    try:
        response = await litellm.aembedding(**params)
        return JSONResponse(response.model_dump())
    except Exception as exc:
        _log_error(exc, model=model_alias, user=getattr(request.state, "user_id", "?"))
        return _handle_error(exc)
