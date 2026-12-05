"""Structured JSON logging with correlation ids and redaction (spec 15.1)."""

from __future__ import annotations

import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
run_id_var: ContextVar[str | None] = ContextVar("run_id", default=None)
job_id_var: ContextVar[str | None] = ContextVar("job_id", default=None)

_CTX = {
    "request_id": request_id_var,
    "trace_id": trace_id_var,
    "run_id": run_id_var,
    "job_id": job_id_var,
}

# Keys whose values must never be logged (secrets, private free text, source text).
_SENSITIVE_KEYS = re.compile(
    r"(authorization|api[_-]?key|token|secret|password|cookie|note|reflection|review_text|"
    r"plot_text|email)",
    re.IGNORECASE,
)
# Secret-looking substrings in free-form messages.
_SECRET_PATTERNS = [
    re.compile(r"(?i)bearer\s+[a-z0-9._\-]+"),
    re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]*"),  # JWT
    re.compile(r"(?i)(api[_-]?key|token|secret)=([^&\s]+)"),
]
REDACTED = "[REDACTED]"


def redact_text(text: str) -> str:
    for pat in _SECRET_PATTERNS:
        text = pat.sub(REDACTED, text)
    return text


def redact(value: Any, key: str | None = None) -> Any:
    if key is not None and _SENSITIVE_KEYS.search(key):
        return REDACTED
    if isinstance(value, dict):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


_STD_ATTRS = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact_text(record.getMessage()),
        }
        for name, var in _CTX.items():
            if (v := var.get()) is not None:
                payload[name] = v
        for k, v in record.__dict__.items():
            if k not in _STD_ATTRS:
                payload[k] = redact(v, k)
        if record.exc_info:
            payload["exc"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
