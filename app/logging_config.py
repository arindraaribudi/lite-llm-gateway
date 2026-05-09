import json
import logging
import re
import socket
from datetime import datetime, timezone

_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")
_HOSTNAME = socket.gethostname()


class JSONFormatter(logging.Formatter):
    """Emit one JSON object per log record — compatible with Datadog, Loki, CloudWatch, etc."""

    def format(self, record: logging.LogRecord) -> str:
        message = _ANSI_ESCAPE.sub("", record.getMessage())

        obj: dict = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": message,
            "hostname": _HOSTNAME,
        }

        if record.exc_info:
            obj["exception"] = self.formatException(record.exc_info)

        return json.dumps(obj, default=str)


def configure_logging(level: str = "INFO") -> None:
    formatter = JSONFormatter()
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level)

    # LiteLLM installs its own ColoredFormatter on its named loggers.
    # Uvicorn sets up its own handlers before the app is imported.
    # Clear both sets and let everything propagate to the root JSON handler.
    for name in (
        "uvicorn", "uvicorn.access", "uvicorn.error",
    ):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.propagate = True

    # LiteLLM emits per-request INFO noise ("LiteLLM completion() model=...").
    # Only pass through at DEBUG level; otherwise raise to WARNING.
    litellm_level = logging.DEBUG if level == "DEBUG" else logging.WARNING
    for name in ("LiteLLM", "LiteLLM Router", "LiteLLM Proxy"):
        lg = logging.getLogger(name)
        lg.handlers.clear()
        lg.setLevel(litellm_level)
        lg.propagate = True
