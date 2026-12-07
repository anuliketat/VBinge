"""Raw payload store: canonical-JSON SHA-256 hash, gzip, path `<source>/<yyyy-mm-dd>/<hash>.json.gz`.
Backends: local directory (dev/tests) and Supabase Storage private bucket (httpx, service role)."""

from __future__ import annotations

import gzip
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import httpx


def canonical_json(payload: Any) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def content_hash(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def payload_path(source: str, h: str, *, now: datetime | None = None, quarantine: bool = False) -> str:
    day = (now or datetime.now(UTC)).strftime("%Y-%m-%d")
    prefix = "quarantine/" if quarantine else ""
    return f"{prefix}{source}/{day}/{h}.json.gz"


class PayloadBackend(Protocol):
    async def put(self, path: str, data: bytes) -> None: ...
    async def get(self, path: str) -> bytes: ...


class LocalBackend:
    def __init__(self, root: Path) -> None:
        self.root = root

    async def put(self, path: str, data: bytes) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    async def get(self, path: str) -> bytes:
        return (self.root / path).read_bytes()


class SupabaseStorageBackend:
    def __init__(
        self,
        supabase_url: str,
        service_role_key: str,
        bucket: str = "raw-payloads",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.bucket = bucket
        self._client = httpx.AsyncClient(
            base_url=f"{supabase_url.rstrip('/')}/storage/v1",
            headers={"Authorization": f"Bearer {service_role_key}", "apikey": service_role_key},
            timeout=30,
            transport=transport,
        )

    async def put(self, path: str, data: bytes) -> None:
        r = await self._client.post(
            f"/object/{self.bucket}/{path}",
            content=data,
            headers={"Content-Type": "application/gzip", "x-upsert": "true"},
        )
        r.raise_for_status()

    async def get(self, path: str) -> bytes:
        r = await self._client.get(f"/object/authenticated/{self.bucket}/{path}")
        r.raise_for_status()
        return r.content


class PayloadStore:
    def __init__(self, backend: PayloadBackend) -> None:
        self.backend = backend

    async def save(
        self, source: str, payload: Any, *, quarantine: bool = False, now: datetime | None = None
    ) -> tuple[str, str]:
        """Store payload; returns (path, sha256). Same payload on the same day maps to the same path."""
        h = content_hash(payload)
        path = payload_path(source, h, now=now, quarantine=quarantine)
        await self.backend.put(path, gzip.compress(canonical_json(payload), mtime=0))
        return path, h

    async def load(self, path: str) -> Any:
        return json.loads(gzip.decompress(await self.backend.get(path)))
