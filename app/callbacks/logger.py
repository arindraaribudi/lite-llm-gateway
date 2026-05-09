import json
import logging
import time
import litellm
from pathlib import Path
from litellm.integrations.custom_logger import CustomLogger
from app.config import get_settings
import app.state as state

_log = logging.getLogger(__name__)

_OTEL_LIB = "com.anthropic.claude_code"
_TOKEN_METRIC = "claude_code.token.usage"
_COST_METRIC = "claude_code.cost.usage"
_NAMESPACE = "ClaudeCode"

_TOKEN_DIMENSIONS = [
    ["OTelLib"],
    ["OTelLib", "model"],
    ["OTelLib", "type"],
    ["OTelLib", "service.name"],
    ["OTelLib", "service.version"],
    ["OTelLib", "os.version"],
    ["OTelLib", "aws.account_id"],
    ["OTelLib", "deployment.environment"],
    ["OTelLib", "session.id"],
    ["OTelLib", "terminal.type"],
    ["OTelLib", "host.arch"],
    ["OTelLib", "os.type"],
    ["OTelLib", "user.id"],
    ["OTelLib", "user.email"],
    ["OTelLib", "department"],
    ["OTelLib", "team"],
    ["OTelLib", "cost_center"],
    ["OTelLib", "location"],
    ["OTelLib", "user.role"],
    ["OTelLib", "organization.id"],
]

_COST_DIMENSIONS = [
    ["OTelLib"],
    ["OTelLib", "model"],
    ["OTelLib", "host.arch"],
    ["OTelLib", "deployment.environment"],
    ["OTelLib", "service.name"],
    ["OTelLib", "os.type"],
    ["OTelLib", "os.version"],
    ["OTelLib", "user.id"],
    ["OTelLib", "terminal.type"],
    ["OTelLib", "service.version"],
    ["OTelLib", "aws.account_id"],
    ["OTelLib", "session.id"],
]


def _normalize_os(os_type: str) -> str:
    mapping = {"macos": "darwin", "windows": "windows", "linux": "linux"}
    return mapping.get(os_type.lower(), os_type.lower())


def _common_attrs(model: str, metadata: dict, settings) -> dict:
    return {
        "OTelLib": _OTEL_LIB,
        "Version": "1",
        "aws.account_id": settings.aws_account_id,
        "deployment.environment": settings.deployment_environment,
        "host.arch": metadata.get("host_arch", ""),
        "model": model,
        "os.type": _normalize_os(metadata.get("os_type", "")),
        "os.version": "",
        "service.name": settings.service_name,
        "service.version": metadata.get("service_version", ""),
        "session.id": metadata.get("session_id", ""),
        "terminal.type": metadata.get("terminal_type", ""),
        "user.id": metadata.get("user_id", ""),
    }


def _token_record(token_type: str, token_count: int, ts_ms: int,
                  model: str, metadata: dict, settings) -> dict:
    rec = _common_attrs(model, metadata, settings)
    rec["_aws"] = {
        "CloudWatchMetrics": [
            {
                "Namespace": _NAMESPACE,
                "Dimensions": _TOKEN_DIMENSIONS,
                "Metrics": [{"Name": _TOKEN_METRIC, "Unit": "tokens", "StorageResolution": 60}],
            }
        ],
        "Timestamp": ts_ms,
    }
    rec[_TOKEN_METRIC] = token_count
    rec["type"] = token_type
    rec["user.email"] = metadata.get("user_id", "")
    rec["user.account_uuid"] = ""
    rec["organization.id"] = metadata.get("organization_id", "")
    rec["department"] = metadata.get("department", "")
    rec["team"] = metadata.get("team", "")
    rec["cost_center"] = metadata.get("cost_center", "")
    rec["location"] = metadata.get("location", "")
    rec["user.role"] = metadata.get("user_role", "")
    return rec


def _cost_record(cost: float, ts_ms: int, model: str, metadata: dict, settings) -> dict:
    rec = _common_attrs(model, metadata, settings)
    rec["_aws"] = {
        "CloudWatchMetrics": [
            {
                "Namespace": _NAMESPACE,
                "Dimensions": _COST_DIMENSIONS,
                "Metrics": [{"Name": _COST_METRIC, "Unit": "USD", "StorageResolution": 60}],
            }
        ],
        "Timestamp": ts_ms,
    }
    rec[_COST_METRIC] = cost
    return rec


class JSONLLogger(CustomLogger):
    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        await self._write(kwargs, response_obj, start_time, end_time, "success")

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        await self._write(kwargs, response_obj, start_time, end_time, "failure")

    async def _write(self, kwargs, response_obj, start_time, end_time, status: str):
        settings = get_settings()
        metadata = kwargs.get("litellm_params", {}).get("metadata", {})
        usage = getattr(response_obj, "usage", None) if response_obj else None

        try:
            cost = litellm.completion_cost(completion_response=response_obj) \
                if response_obj else 0.0
        except Exception:
            cost = 0.0

        input_tokens = getattr(usage, "prompt_tokens", 0) if usage else 0
        output_tokens = getattr(usage, "completion_tokens", 0) if usage else 0
        cache_write = getattr(usage, "cache_creation_input_tokens", 0) or 0
        cache_read = getattr(usage, "cache_read_input_tokens", 0) or 0
        cache_hit = bool(kwargs.get("cache_hit", False))
        model = kwargs.get("model", "")
        user_id = metadata.get("user_id", "")
        ts_ms = int(time.time() * 1000)

        _log.info(
            "request model=%s user=%s status=%s input=%d output=%d "
            "cache_write=%d cache_read=%d cost=%.6f",
            metadata.get("model_alias", model),
            user_id,
            status,
            input_tokens,
            output_tokens,
            cache_write,
            cache_read,
            cost,
        )

        log_dir = Path(settings.log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)

        # --- OTel log: one EMF record per token type + one cost record ---
        otel_lines = []
        for token_type, count in [
            ("input", input_tokens),
            ("output", output_tokens),
            ("cache_creation", cache_write),
            ("cache_read", cache_read),
        ]:
            if count > 0:
                otel_lines.append(json.dumps(
                    _token_record(token_type, count, ts_ms, model, metadata, settings)
                ))
        if cost > 0:
            otel_lines.append(json.dumps(
                _cost_record(cost, ts_ms, model, metadata, settings)
            ))

        # --- Transaction log: one record per request ---
        tx = {
            "timestamp": ts_ms,
            "request_id": metadata.get("request_id", ""),
            "user_id": user_id,
            "client_ip": metadata.get("client_ip", ""),
            "model_alias": metadata.get("model_alias", ""),
            "model": model,
            "session_id": metadata.get("session_id", ""),
            "status": status,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_creation_input_tokens": cache_write,
            "cache_read_input_tokens": cache_read,
            "total_tokens": input_tokens + output_tokens + cache_write + cache_read,
            "cost_usd": cost,
            "latency_ms": int((end_time - start_time).total_seconds() * 1000),
            "cache_hit": cache_hit,
            "stream": kwargs.get("stream", False),
            "error": str(kwargs.get("exception")) if kwargs.get("exception") else None,
        }

        async with state.log_file_lock:
            if otel_lines:
                with open(log_dir / "usage.jsonl", "a") as f:
                    f.write("\n".join(otel_lines) + "\n")
            with open(log_dir / "transactions.jsonl", "a") as f:
                f.write(json.dumps(tx) + "\n")
