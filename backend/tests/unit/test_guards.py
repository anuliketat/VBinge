import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vbinge.api import idempotency
from vbinge.api.errors import install_error_handlers
from vbinge.settings import Env


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(
        idempotency, "get_env", lambda: Env(app_origin="http://localhost:3000", _env_file=None)
    )
    app = FastAPI()
    install_error_handlers(app)

    @app.post("/m")
    def m(key: idempotency.MutationKey):
        return {"key": key}

    return TestClient(app)


def test_rejects_missing_or_foreign_origin(client):
    assert client.post("/m", headers={"idempotency-key": "k" * 10}).status_code == 403
    r = client.post("/m", headers={"origin": "https://evil.example", "idempotency-key": "k" * 10})
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_ORIGIN"


def test_requires_idempotency_key(client):
    r = client.post("/m", headers={"origin": "http://localhost:3000"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"


def test_accepts_valid_guards(client):
    r = client.post("/m", headers={"origin": "http://localhost:3000", "idempotency-key": "abcdefgh12"})
    assert r.status_code == 200


def test_unhandled_error_is_sanitized():
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/boom")
    def boom():
        raise RuntimeError("secret-token-123 leaked")

    r = TestClient(app, raise_server_exceptions=False).get("/boom")
    assert r.status_code == 500 and "secret" not in r.text and r.json()["error"]["retryable"] is True
