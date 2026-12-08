"""ModelGateway: routing + fallback, budgets, structured output with one repair, quarantine, cache,
privacy filter, and an ops.model_runs row for every call (spec 14)."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from vbinge.llm_gateway.client import ChatClient, ChatResult, OpenAICompatClient
from vbinge.llm_gateway.errors import (
    AllProvidersExhausted,
    CapabilityNotConfigured,
    NoPermittedProvider,
    OutputQuarantined,
    ProviderFailure,
)
from vbinge.llm_gateway.sanitize import SYSTEM_BOUNDARY
from vbinge.settings import CapabilityCfg, Config, Env, get_config, get_env

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
PLACEHOLDER = "TODO"


@dataclass(frozen=True)
class Prompt:
    prompt_id: str
    version: str
    system: str
    user: str  # already assembled; untrusted text must be wrapped with sanitize.wrap_untrusted


@dataclass(frozen=True)
class GatewayResult[T: BaseModel]:
    output: T
    provider: str
    model: str
    run_id: str
    cached: bool
    repaired: bool


def _hash(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def extract_json(raw: str) -> Any:
    s = raw.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", s, re.DOTALL)
    if m:
        s = m.group(1)
    return json.loads(s)


class ModelGateway:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        *,
        config: Config | None = None,
        env: Env | None = None,
        client: ChatClient | None = None,
    ) -> None:
        self.sm = sessionmaker
        self.cfg = (config or get_config()).models
        self.ontology_version = (config or get_config()).ontology.version
        self.env = env or get_env()
        self.client: ChatClient = client or OpenAICompatClient()

    # -- provider resolution -------------------------------------------------------------------
    def _endpoint(self, provider: str) -> tuple[str, str | None] | None:
        p = self.cfg.providers[provider]
        base = p.base_url or (self.env.ollama_base_url if provider == "ollama" else None)
        if not base:
            return None
        key = getattr(self.env, p.api_key_env.lower(), None) if p.api_key_env else None
        if p.api_key_env and not key:
            return None
        return base, key

    def usable_chain(self, capability: str, *, private_notes: bool) -> list[tuple[str, str]]:
        cap = self.cfg.capabilities.get(capability)
        if cap is None or not cap.enabled:
            raise CapabilityNotConfigured(f"capability {capability!r} is not enabled")
        configured: list[tuple[str, str]] = []
        for entry in cap.chain:
            provider, _, model = entry.partition(":")
            if model.startswith(PLACEHOLDER) or self._endpoint(provider) is None:
                continue
            configured.append((provider, model))
        if not configured:
            raise CapabilityNotConfigured(
                f"{capability}: no chain entry has a real model id, an API key and a base URL"
            )
        if private_notes:
            configured = [c for c in configured if self.cfg.providers[c[0]].private_notes_ok]
            if not configured:
                raise NoPermittedProvider(f"{capability}: no configured provider may receive private notes")
        return configured

    # -- budgets -------------------------------------------------------------------------------
    async def _take_budget(self, provider: str, capability: str, interactive: bool) -> bool:
        limit = self.cfg.providers[provider].daily_request_budget
        if limit is None:
            await self._count(provider)
            return True
        reserve = max((c.reserved_interactive_budget or 0 for c in self.cfg.capabilities.values()), default=0)
        cap_limit = limit if interactive else max(limit - reserve, 0)
        async with self.sm() as s:
            used = (
                await s.execute(
                    text(
                        "SELECT requests FROM ops.api_usage WHERE source_key=:k AND usage_date=current_date"
                    ),
                    {"k": f"llm:{provider}"},
                )
            ).scalar()
        if (used or 0) >= cap_limit:
            return False
        await self._count(provider)
        return True

    async def _count(self, provider: str, *, rate_limited: bool = False, error: bool = False) -> None:
        async with self.sm() as s:
            await s.execute(
                text(
                    "INSERT INTO ops.api_usage (source_key, requests, errors, rate_limited) VALUES (:k,:r,:e,:l) "
                    "ON CONFLICT (source_key, usage_date) DO UPDATE SET requests = ops.api_usage.requests + :r, "
                    "errors = ops.api_usage.errors + :e, rate_limited = ops.api_usage.rate_limited + :l"
                ),
                {
                    "k": f"llm:{provider}",
                    "r": 0 if (rate_limited or error) else 1,
                    "e": int(error),
                    "l": int(rate_limited),
                },
            )
            await s.commit()

    # -- main entry ----------------------------------------------------------------------------
    async def run(
        self,
        capability: str,
        prompt: Prompt,
        output_model: type[T],
        *,
        input_payload: Any,
        private_notes: bool = False,
        interactive: bool = False,
        schema_version: str = "1",
    ) -> GatewayResult[T]:
        cap = self.cfg.capabilities[capability] if capability in self.cfg.capabilities else None
        chain = self.usable_chain(capability, private_notes=private_notes)
        assert cap is not None
        input_hash = _hash(input_payload, prompt.prompt_id)
        cached = await self._cache_get(capability, input_hash, prompt.version, schema_version, output_model)
        if cached is not None:
            return cached
        schema = output_model.model_json_schema()
        messages = [
            {"role": "system", "content": f"{prompt.system}\n\n{SYSTEM_BOUNDARY}"},
            {"role": "user", "content": prompt.user},
        ]
        last_quarantine: tuple[str, str, str] | None = None
        for provider, model in chain:
            if not await self._take_budget(provider, capability, interactive):
                continue
            endpoint = self._endpoint(provider)
            assert endpoint is not None
            base, key = endpoint
            t0 = time.monotonic()
            retries = 0
            try:
                res = await self._call(base, key, model, messages, schema, cap)
            except ProviderFailure as exc:
                await self._count(
                    provider, rate_limited=exc.kind == "RATE_LIMITED", error=exc.kind != "RATE_LIMITED"
                )
                await self._record(capability, provider, model, prompt, schema_version, input_hash, "FAILED",
                                   None, None, t0, 0, exc.kind, None, interactive)  # fmt: skip
                continue
            parsed, err = self._validate(res.text, output_model)
            status = "VALID"
            if parsed is None:  # one constrained repair attempt on the same provider
                retries = 1
                repair = messages + [
                    {"role": "assistant", "content": res.text[:3000]},
                    {"role": "user", "content": f"That was invalid ({err}). Reply again with only a JSON object that matches the schema."},
                ]  # fmt: skip
                try:
                    res2 = await self._call(base, key, model, repair, schema, cap)
                    parsed, err = self._validate(res2.text, output_model)
                    res = res2
                    status = "REPAIRED"
                except ProviderFailure as exc:
                    await self._count(
                        provider, rate_limited=exc.kind == "RATE_LIMITED", error=exc.kind != "RATE_LIMITED"
                    )
            if parsed is None:
                run_id = await self._record(capability, provider, model, prompt, schema_version, input_hash,
                                            "QUARANTINED", res, None, t0, retries, "SCHEMA_INVALID", res.text[:4000], interactive)  # fmt: skip
                last_quarantine = (run_id, provider, model)
                break  # spec 14.3: repair once, then quarantine; do not shop for a lucky answer
            run_id = await self._record(capability, provider, model, prompt, schema_version, input_hash, status,
                                        res, parsed, t0, retries, None, None, interactive)  # fmt: skip
            return GatewayResult(parsed, provider, model, run_id, False, status == "REPAIRED")
        if last_quarantine:
            raise OutputQuarantined(
                f"{capability}: output stayed invalid after repair (run {last_quarantine[0]})"
            )
        await self._alert_exhausted(capability)
        raise AllProvidersExhausted(f"{capability}: every provider failed or is out of budget")

    async def _call(
        self,
        base: str,
        key: str | None,
        model: str,
        messages: list[dict[str, str]],
        schema: dict[str, Any],
        cap: CapabilityCfg,
    ) -> ChatResult:
        return await self.client.complete(
            base_url=base,
            api_key=key,
            model=model,
            messages=messages,
            json_schema=schema,
            temperature=cap.temperature,
            max_tokens=cap.max_tokens,
            timeout_s=cap.timeout_s or 30.0,
        )

    @staticmethod
    def _validate(raw: str, model: type[T]) -> tuple[T | None, str]:
        try:
            return model.model_validate(extract_json(raw)), ""
        except (ValueError, ValidationError) as exc:
            return None, type(exc).__name__ + ": " + str(exc)[:300]

    # -- persistence ---------------------------------------------------------------------------
    async def _record(self, capability: str, provider: str, model: str, prompt: Prompt, schema_version: str,
                      input_hash: str, status: str, res: Any, parsed: BaseModel | None, t0: float, retries: int,
                      error_code: str | None, quarantined: str | None, interactive: bool) -> str:  # fmt: skip
        out_json = parsed.model_dump_json() if parsed else None
        async with self.sm() as s:
            run_id = (
                await s.execute(
                    text(
                        "INSERT INTO ops.model_runs (capability, provider, model, prompt_id, prompt_version, schema_version, "
                        "ontology_version, params, input_hash, output_hash, tokens_in, tokens_out, latency_ms, retries, "
                        "validation_status, cost_usd, output, error_code, quarantined_text, interactive) VALUES "
                        "(:c,:p,:m,:pid,:pv,:sv,:ov,CAST(:params AS jsonb),:ih,:oh,:ti,:to,:lat,:r,:st,0,CAST(:out AS jsonb),:ec,:qt,:i) "
                        "RETURNING id::text"
                    ),
                    {
                        "c": capability,
                        "p": provider,
                        "m": model,
                        "pid": prompt.prompt_id,
                        "pv": prompt.version,
                        "sv": schema_version,
                        "ov": self.ontology_version,
                        "params": "{}",
                        "ih": input_hash,
                        "oh": _hash(out_json) if out_json else None,
                        "ti": getattr(res, "tokens_in", None),
                        "to": getattr(res, "tokens_out", None),
                        "lat": int((time.monotonic() - t0) * 1000),
                        "r": retries,
                        "st": status,
                        "out": out_json,
                        "ec": error_code,
                        "qt": quarantined,
                        "i": interactive,
                    },
                )  # fmt: skip
            ).scalar_one()
            await s.commit()
        return str(run_id)

    async def _cache_get(self, capability: str, input_hash: str, prompt_version: str, schema_version: str,
                         output_model: type[T]) -> GatewayResult[T] | None:  # fmt: skip
        async with self.sm() as s:
            row = (
                await s.execute(
                    text(
                        "SELECT id::text, provider, model, output FROM ops.model_runs WHERE capability=:c AND input_hash=:h "
                        "AND prompt_version=:pv AND schema_version=:sv AND validation_status IN ('VALID','REPAIRED') "
                        "AND output IS NOT NULL ORDER BY created_at DESC LIMIT 1"
                    ),
                    {"c": capability, "h": input_hash, "pv": prompt_version, "sv": schema_version},
                )
            ).first()
        if row is None:
            return None
        try:
            return GatewayResult(output_model.model_validate(row[3]), row[1], row[2], row[0], True, False)
        except ValidationError:
            return None

    async def _alert_exhausted(self, capability: str) -> None:
        async with self.sm() as s:
            await s.execute(
                text(
                    "INSERT INTO ops.audit_events (actor, action, target, detail) VALUES "
                    "('system','llm_exhausted',:t,CAST('{}' AS jsonb))"
                ),
                {"t": capability},
            )
            await s.commit()
