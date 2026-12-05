import time
import uuid
from typing import Annotated

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from vbinge.api import auth
from vbinge.api.errors import install_error_handlers
from vbinge.settings import Env

SECRET = "test-secret-test-secret-test-secret-1234"
ISS = "https://proj.supabase.co/auth/v1"


@pytest.fixture
def client(monkeypatch):
    env = Env(
        supabase_url="https://proj.supabase.co",
        supabase_jwt_secret=SECRET,
        auth_allowed_emails="Me@Example.com",
        _env_file=None,
    )
    monkeypatch.setattr(auth, "get_env", lambda: env)
    app = FastAPI()
    install_error_handlers(app)
    verifier = auth.JwtVerifier(env)
    app.dependency_overrides[auth.get_verifier] = lambda: verifier

    @app.get("/who")
    def who(user: Annotated[auth.AuthUser, Depends(auth.current_user)]):
        return {"email": user.email, "id": str(user.auth_user_id)}

    return TestClient(app)


def token(**over):
    claims = {
        "sub": str(uuid.uuid4()),
        "email": "me@example.com",
        "aud": "authenticated",
        "iss": ISS,
        "exp": int(time.time()) + 600,
    } | over
    return jwt.encode({k: v for k, v in claims.items() if v is not None}, SECRET, algorithm="HS256")


def get(client, tok=None):
    return client.get("/who", headers={"authorization": f"Bearer {tok}"} if tok else {})


def test_valid_token_allowlisted_email(client):
    r = get(client, token())
    assert r.status_code == 200 and r.json()["email"] == "me@example.com"


def test_missing_token_401_with_error_contract(client):
    r = get(client)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHENTICATED" and "request_id" in r.json()["error"]


def test_expired_token_rejected(client):
    assert get(client, token(exp=int(time.time()) - 10)).status_code == 401


def test_wrong_audience_rejected(client):
    assert get(client, token(aud="anon")).status_code == 401


def test_wrong_issuer_rejected(client):
    assert get(client, token(iss="https://evil.example/auth/v1")).status_code == 401


def test_bad_signature_rejected(client):
    bad = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "aud": "authenticated",
            "iss": ISS,
            "exp": int(time.time()) + 60,
            "email": "me@example.com",
        },
        "x" * 40,
        algorithm="HS256",
    )
    assert get(client, bad).status_code == 401


def test_alg_none_rejected(client):
    unsigned = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "aud": "authenticated",
            "iss": ISS,
            "exp": int(time.time()) + 60,
            "email": "me@example.com",
        },
        None,
        algorithm="none",
    )
    assert get(client, unsigned).status_code == 401


def test_non_allowlisted_email_403(client):
    r = get(client, token(email="other@example.com"))
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN_EMAIL"


def test_missing_email_403(client):
    assert get(client, token(email=None)).status_code == 403
