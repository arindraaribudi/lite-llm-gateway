import json
import socket
import litellm
from datetime import datetime, timezone
from pathlib import Path
from litellm.integrations.custom_logger import CustomLogger
from app.config import get_settings
import app.state as state

_HOSTNAME = socket.gethostname()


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

        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "request_id": metadata.get("request_id", ""),
            "user_id": metadata.get("user_id", ""),
            "model_alias": metadata.get("model_alias", ""),
            "model_actual": kwargs.get("model", ""),
            "input_tokens": getattr(usage, "prompt_tokens", 0) if usage else 0,
            "output_tokens": getattr(usage, "completion_tokens", 0) if usage else 0,
            "total_tokens": getattr(usage, "total_tokens", 0) if usage else 0,
            "cost_usd": cost,
            "latency_ms": int((end_time - start_time).total_seconds() * 1000),
            "status": status,
            "error": str(kwargs.get("exception")) if kwargs.get("exception") else None,
            "stream": kwargs.get("stream", False),
            "hostname": _HOSTNAME,
        }

        log_path = Path(settings.log_dir) / "usage.jsonl"
        log_path.parent.mkdir(parents=True, exist_ok=True)

        async with state.log_file_lock:
            with open(log_path, "a") as f:
                f.write(json.dumps(record) + "\n")
