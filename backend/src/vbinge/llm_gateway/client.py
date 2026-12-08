"""OpenAI-compatible chat client (one code path for Gemini, Groq, OpenRouter and Ollama)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import httpx

from vbinge.llm_gateway.errors import ProviderFailure


@dataclass(frozen=True)
class ChatResult:
    text: str
    tokens_in: int | None
    tokens_out: int | None


class ChatClient(Protocol):
    async def complete(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        messages: list[dict[str, str]],
        json_schema: dict[str, Any] | None,
        temperature: float,
        max_tokens: int | None,
        timeout_s: float,
    ) -> ChatResult: ...


class OpenAICompatClient:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def complete(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        messages: list[dict[str, str]],
        json_schema: dict[str, Any] | None,
        temperature: float,
        max_tokens: int | None,
        timeout_s: float,
    ) -> ChatResult:
        body: dict[str, Any] = {"model": model, "messages": messages, "temperature": temperature}
        if max_tokens:
            body["max_tokens"] = max_tokens
        # Ask for JSON where the provider supports it; the gateway validates regardless.
        body["response_format"] = (
            {"type": "json_schema", "json_schema": {"name": "output", "schema": json_schema, "strict": False}}
            if json_schema
            else {"type": "json_object"}
        )
        headers = {"authorization": f"Bearer {api_key}"} if api_key else {}
        try:
            async with httpx.AsyncClient(timeout=timeout_s, transport=self._transport) as c:
                r = await c.post(f"{base_url.rstrip('/')}/chat/completions", json=body, headers=headers)
        except httpx.TimeoutException as exc:
            raise ProviderFailure("TIMEOUT", type(exc).__name__) from exc
        except httpx.HTTPError as exc:
            raise ProviderFailure("UPSTREAM", type(exc).__name__) from exc
        if r.status_code == 429:
            raise ProviderFailure("RATE_LIMITED")
        if r.status_code >= 400:
            # Status only: provider error bodies can echo the prompt, which may hold private notes.
            raise ProviderFailure("UPSTREAM", f"http {r.status_code}")
        try:
            data = r.json()
            usage = data.get("usage") or {}
            return ChatResult(
                data["choices"][0]["message"]["content"] or "",
                usage.get("prompt_tokens"),
                usage.get("completion_tokens"),
            )
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderFailure("UPSTREAM", "malformed response") from exc
