"""Transport to the optional AI provider (Claude or Groq).

This module only sends a prompt and returns the JSON object the model wrote. What is asked, and
which answers are acceptable, is decided in services/explain.py. Credentials stay in request
headers: they are never part of a prompt, a returned value, or an error message.
"""
from __future__ import annotations

import asyncio
import json
from abc import ABC, abstractmethod
from typing import Any

import httpx

from models.domain import ProviderSettings


class ProviderError(Exception):
    """A safe, user-facing provider failure without response text or credentials."""


DEFAULT_MODELS: dict[str, str] = {"claude": "claude-sonnet-5-5", "groq": "qwen/qwen3.8-27b", "mock": "offline"}
MAX_RESPONSE_BYTES = 96 * 1024
GROQ_OUTPUT_TOKENS = 8192   # Groq counts this against its per-minute token limit.
CLAUDE_OUTPUT_TOKENS = 16000    # Room for the model's own thinking as well as the answer.
REQUEST_SECONDS = 90        # One service's findings. vercel.json allows a request 120 seconds.


def model_name(settings: ProviderSettings) -> str:
    return settings.model or DEFAULT_MODELS[settings.provider]


class LLMProvider(ABC):
    """Strategy interface: one prompt in, one JSON object out."""

    @abstractmethod
    async def complete(self, system: str, user: str, schema: dict[str, Any]) -> Any:
        raise NotImplementedError


class _HTTPProvider(LLMProvider):
    """Shared bounded HTTP transport with safe errors and no automatic retries."""

    provider_name: str

    def __init__(self, settings: ProviderSettings, client: httpx.AsyncClient | None = None) -> None:
        self.settings = settings
        self.model = model_name(settings)
        self._client = client

    async def _post(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        """Read at most 96 KiB and avoid redirects, retry loops, and raw error text."""
        try:
            async with asyncio.timeout(REQUEST_SECONDS):
                if self._client is not None:
                    return await self._read(self._client, url, headers, body)
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(REQUEST_SECONDS, connect=5.0),
                    follow_redirects=False,
                    trust_env=True,
                ) as client:
                    return await self._read(client, url, headers, body)
        except TimeoutError as exc:
            raise ProviderError("The AI provider request timed out.") from exc

    async def _read(self, client: httpx.AsyncClient, url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        try:
            async with client.stream(
                "POST", url, headers=headers, json=body,
                timeout=httpx.Timeout(REQUEST_SECONDS, connect=5.0), follow_redirects=False,
            ) as response:
                if response.status_code in {401, 403}:
                    raise ProviderError("The AI provider rejected authentication or access.")
                if response.status_code in {400, 404, 422}:
                    raise ProviderError("The provider rejected the model or request. Check model availability and API credits in the provider console.")
                if response.status_code == 413:
                    raise ProviderError("The assessment exceeds the provider request limit. Try a smaller assessment scope.")
                if response.status_code == 429:
                    raise ProviderError("The AI provider rate or quota limit was reached.")
                if not 200 <= response.status_code < 300:
                    raise ProviderError("The AI provider returned an unsuccessful response.")
                raw = bytearray()
                async for chunk in response.aiter_bytes():
                    raw.extend(chunk)
                    if len(raw) > MAX_RESPONSE_BYTES:
                        raise ProviderError("The AI provider response exceeded the safe size limit.")
                return json.loads(raw)
        except httpx.TimeoutException as exc:
            raise ProviderError("The AI provider request timed out.") from exc
        except httpx.HTTPError as exc:
            raise ProviderError("The AI provider could not be reached.") from exc
        except (ValueError, UnicodeError) as exc:
            raise ProviderError("The AI provider returned an unreadable response.") from exc

    @staticmethod
    def _parse(value: Any) -> Any:
        if not isinstance(value, str):
            raise ProviderError("The AI provider returned no explanation text.")
        try:
            return json.loads(value)
        except (ValueError, TypeError) as exc:
            raise ProviderError("AI output was not valid JSON.") from exc

    def _require_key(self) -> None:
        if not self.settings.api_key.strip():
            raise ProviderError("An API key is required for the selected AI provider.")
        if any(ord(c) < 33 or ord(c) > 126 for c in self.settings.api_key.strip()):
            raise ProviderError("The API key contains invalid characters. Paste the key without spaces or line breaks.")


class GroqProvider(_HTTPProvider):
    """Groq's OpenAI-compatible REST strategy with a fixed official endpoint."""

    provider_name = "groq"

    async def complete(self, system: str, user: str, schema: dict[str, Any]) -> Any:
        # JSON mode guarantees JSON, not this schema; the prompt describes it and the caller validates it.
        self._require_key()
        payload = await self._post(
            "https://api.groq.com/openai/v1/chat/completions",
            {"Authorization": f"Bearer {self.settings.api_key.strip()}", "Content-Type": "application/json"},
            {
                "model": self.model,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "temperature": 0.2,
                "max_completion_tokens": GROQ_OUTPUT_TOKENS,
                "response_format": {"type": "json_object"},
            },
        )
        try:
            choice = payload["choices"][0]
            if choice.get("finish_reason", "stop") != "stop":
                raise ProviderError("Groq did not finish a complete explanation.")
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("Groq returned no usable explanation.") from exc
        return self._parse(content)


class ClaudeProvider(_HTTPProvider):
    """Claude through Anthropic's official Messages API, with the schema enforced by the API."""

    provider_name = "claude"

    async def complete(self, system: str, user: str, schema: dict[str, Any]) -> Any:
        self._require_key()
        payload = await self._post(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": self.settings.api_key.strip(), "anthropic-version": "2023-06-01",
             "Content-Type": "application/json"},
            {"model": self.model, "system": system, "max_tokens": CLAUDE_OUTPUT_TOKENS,
             "output_config": {"format": {"type": "json_schema", "schema": schema}},
             "messages": [{"role": "user", "content": user}]},
        )
        if not isinstance(payload, dict) or payload.get("stop_reason") != "end_turn":
            raise ProviderError("Claude did not finish a complete explanation.")
        content = "".join(part.get("text", "") for part in payload.get("content", [])
                          if part.get("type") == "text")
        return self._parse(content)


def create_provider(settings: ProviderSettings, client: httpx.AsyncClient | None = None) -> LLMProvider:
    """Construct the configured strategy; injected clients remain caller-owned."""
    providers: dict[str, type[_HTTPProvider]] = {"claude": ClaudeProvider, "groq": GroqProvider}
    if settings.provider not in providers:
        raise ProviderError("No AI provider is configured.")
    return providers[settings.provider](settings, client)


async def complete_json(settings: ProviderSettings, system: str, user: str, schema: dict[str, Any],
                        client: httpx.AsyncClient | None = None) -> Any:
    """Run one request. Every failure is a ProviderError whose message is safe to show."""
    try:
        return await create_provider(settings, client).complete(system, user, schema)
    except ProviderError:
        raise
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as error:
        # Third-party messages may contain keys, endpoint details, or generated content.
        raise ProviderError("The provider returned an invalid response. Test the connection in AI settings.") from error
