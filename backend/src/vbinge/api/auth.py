"""Supabase JWT verification + single-email allowlist (spec 15.1). profile_id is never client-supplied."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated, Any
from uuid import UUID

import jwt
from fastapi import Depends, Request
from jwt import PyJWKClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from vbinge.api.errors import ApiError
from vbinge.db.session import get_session
from vbinge.settings import Env, get_env


@dataclass(frozen=True)
class AuthUser:
    auth_user_id: UUID
    email: str


class JwtVerifier:
    """Verifies Supabase access tokens: asymmetric via JWKS, or HS256 with the legacy JWT secret."""

    def __init__(self, env: Env) -> None:
        self._secret = env.supabase_jwt_secret
        self._issuer = f"{env.supabase_url.rstrip('/')}/auth/v1" if env.supabase_url else None
        self._jwks = (
            PyJWKClient(f"{self._issuer}/.well-known/jwks.json", cache_keys=True) if self._issuer else None
        )

    def verify(self, token: str) -> dict[str, Any]:
        try:
            alg = jwt.get_unverified_header(token).get("alg", "")
            if alg == "HS256":
                if not self._secret:
                    raise ApiError("UNAUTHENTICATED", "Invalid token.", 401)
                key: Any = self._secret
                algs = ["HS256"]
            elif alg in ("ES256", "RS256") and self._jwks:
                key = self._jwks.get_signing_key_from_jwt(token).key
                algs = [alg]
            else:
                raise ApiError("UNAUTHENTICATED", "Invalid token.", 401)
            return jwt.decode(
                token,
                key,
                algorithms=algs,
                audience="authenticated",
                issuer=self._issuer,
                options={"require": ["exp", "sub"]},
            )
        except ApiError:
            raise
        except jwt.PyJWTError:
            raise ApiError("UNAUTHENTICATED", "Invalid or expired token.", 401) from None


@lru_cache
def get_verifier() -> JwtVerifier:
    return JwtVerifier(get_env())


def current_user(request: Request, verifier: Annotated[JwtVerifier, Depends(get_verifier)]) -> AuthUser:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise ApiError("UNAUTHENTICATED", "Authentication required.", 401)
    claims = verifier.verify(token)
    email = str(claims.get("email", "")).lower()
    if not email or email not in get_env().allowed_emails:
        raise ApiError("FORBIDDEN_EMAIL", "This account is not allowed.", 403)
    try:
        return AuthUser(UUID(str(claims["sub"])), email)
    except ValueError:
        raise ApiError("UNAUTHENTICATED", "Invalid token.", 401) from None


async def current_profile_id(
    user: Annotated[AuthUser, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> UUID:
    """Maps the verified auth user to taste.user_profiles (created on first login)."""
    row = (
        await session.execute(
            text(
                """INSERT INTO taste.user_profiles (auth_user_id, email) VALUES (:u, :e)
                   ON CONFLICT (auth_user_id) DO UPDATE SET email = EXCLUDED.email
                   RETURNING id"""
            ),
            {"u": user.auth_user_id, "e": user.email},
        )
    ).one()
    await session.commit()
    return UUID(str(row[0]))
