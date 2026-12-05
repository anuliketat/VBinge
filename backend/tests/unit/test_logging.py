import json
import logging

from vbinge.logging import JsonFormatter, redact, request_id_var


def _fmt(msg, **extra):
    rec = logging.LogRecord("t", logging.INFO, "f", 1, msg, (), None)
    rec.__dict__.update(extra)
    return json.loads(JsonFormatter().format(rec))


def test_redacts_sensitive_keys_and_secret_text():
    out = _fmt(
        "auth Bearer abc.def.ghi failed",
        api_key="sk-123",
        note="my private reflection",
        title_id="u1",
    )
    assert "abc.def.ghi" not in out["msg"]
    assert out["api_key"] == "[REDACTED]" and out["note"] == "[REDACTED]"
    assert out["title_id"] == "u1"


def test_context_ids_included():
    tok = request_id_var.set("req_1")
    try:
        assert _fmt("x")["request_id"] == "req_1"
    finally:
        request_id_var.reset(tok)


def test_nested_redaction():
    assert redact({"a": {"token": "t", "ok": 1}}) == {"a": {"token": "[REDACTED]", "ok": 1}}
