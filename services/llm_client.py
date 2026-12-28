"""Transport to the optional AI provider (Claude or Groq).

This module only sends a prompt and returns the JSON object the model wrote. What is asked, and
which answers are acceptable, is decided in services/explain.py. Credentials stay in request
headers: they are never part of a prompt, a returned value, or an error message.
"""
from __future__ import annotations

import asyncio
import json
import re
from abc import ABC, abstractmethod
from typing import Any

import httpx

from models.domain import ProviderSettings


class ProviderError(Exception):
    """A safe, user-facing provider failure without response text or credentials."""


DEFAULT_MODELS: dict[str, str] = {"claude": "claude-sonnet-5-5", "groq": "qwen/qwen3.8-27b", "mock": "offline"}
MAX_RESPONSE_BYTES = 96 * 1024
MAX_ERROR_BYTES = 8 * 1024
# Groq models that can be held to a JSON schema. Others only promise some JSON object.
GROQ_SCHEMA_MODELS = {"qwen/qwen3.8-27b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"}
GROQ_OUTPUT_TOKENS = 8192   # Groq counts this against its per-minute token limit.
CLAUDE_OUTPUT_TOKENS = 16000    # Room for the model's own thinking as well as the answer.
CLAUDE_EFFORT = "low"       # Thinking is billed as output. The text only restates supplied facts, so little is needed.
CLAUDE_WITHOUT_EFFORT = ("claude-haiku-4-5", "claude-sonnet-4-5", "claude-opus-4-1")   # These refuse the setting.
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
                if not 200 <= response.status_code < 300:
                    raise ProviderError(await self._explain_failure(response))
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

    async def _explain_failure(self, response: httpx.Response) -> str:
        """Say what to fix. The provider's own words go to the server log only, without the key."""
        raw = bytearray()
        async for chunk in response.aiter_bytes():
            raw.extend(chunk)
            if len(raw) >= MAX_ERROR_BYTES:
                break
        try:
            error = json.loads(raw)["error"]
            code, detail = str(error.get("code") or error.get("type") or ""), str(error.get("message") or "")
        except (ValueError, UnicodeError, KeyError, TypeError, AttributeError):
            code = detail = ""
        code = code if re.fullmatch(r"[a-z_]{1,60}", code) else ""
        status, name = response.status_code, self.provider_name.title()
        logged = " ".join(detail.replace(self.settings.api_key.strip(), "[key]").split())[:300]
        print(f"{name} refused a request: status {status} {code} (model {self.model}). {logged}", flush=True)
        lowered = detail.lower()
        if status == 402 or "credit balance" in lowered:
            return (f"The {name} API account has no credits left. The key itself was accepted. Add credits under Billing in the "
                    f"{name} console, then try again.")
        if status == 401:
            return f"{name} did not accept the API key (authentication failed). Check the key set on the server."
        if status == 403:
            return f"{name} accepted the request but the API key has no permission for it. Check the key's access to the model {self.model}."
        if status == 404 or code in {"model_not_found", "model_decommissioned", "model_not_active"}:
            return f"The model {self.model} is not available to this {name} API key. Change or remove AI_MODEL on the server."
        if code == "json_validate_failed":
            return f"{name} could not finish a well-formed explanation. Try again."
        if status == 413:
            return "The assessment exceeds the provider request limit. Try a smaller assessment scope."
        if status == 429:
            return "The AI provider rate or quota limit was reached."
        if status in {400, 422}:
            return f"{name} rejected the request ({status}{', ' + code if code else ''}). The server log has the reason {name} gave."
        return f"The AI provider returned an unsuccessful response ({status})."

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
        self._require_key()
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": 0.2,
            "max_completion_tokens": GROQ_OUTPUT_TOKENS,
            # Without a schema the prompt still describes the format, and the caller checks it either way.
            "response_format": {"type": "json_schema", "json_schema": {"name": "explanations", "strict": True, "schema": schema}}
            if self.model in GROQ_SCHEMA_MODELS else {"type": "json_object"},
        }
        if self.model.startswith("qwen/"):
            body["reasoning_format"] = "hidden"     # Groq refuses JSON output with this model's raw reasoning in it.
        payload = await self._post(
            "https://api.groq.com/openai/v1/chat/completions",
            {"Authorization": f"Bearer {self.settings.api_key.strip()}", "Content-Type": "application/json"},
            body,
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
        output: dict[str, Any] = {"format": {"type": "json_schema", "schema": schema}}
        if not self.model.startswith(CLAUDE_WITHOUT_EFFORT):
            output["effort"] = CLAUDE_EFFORT
        payload = await self._post(
            "https://api.anthropic.com/v1/messages",
            {"x-api-key": self.settings.api_key.strip(), "anthropic-version": "2023-06-01",
             "Content-Type": "application/json"},
            {"model": self.model, "system": system, "max_tokens": CLAUDE_OUTPUT_TOKENS,
             "output_config": output,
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
