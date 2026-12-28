"""Provider contract tests use fake transports; no credentials or remote calls."""
from __future__ import annotations

import contextlib
import io
import json
import unittest

import httpx

from models.domain import ProviderSettings
from services.llm_client import (
    ClaudeProvider, GroqProvider, LLMProvider, MAX_RESPONSE_BYTES, ProviderError, complete_json, create_provider,
)

ANSWER = {"findings": {"s3_1": "text"}}
SCHEMA = {"type": "object"}


def claude_response(output: object = None) -> dict:
    return {"stop_reason": "end_turn", "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": json.dumps(output or ANSWER)}]}


def groq_response(output: object = None) -> dict:
    return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(output or ANSWER)}}]}


async def ask(handler, provider="groq", key="top-secret", model="", **options):
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), **options) as client:
        return await complete_json(ProviderSettings(provider=provider, api_key=key, model=model), "System text", "User text", SCHEMA, client)


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def assert_fails(self, handler, message: str = "", **options) -> ProviderError:
        with self.assertRaises(ProviderError) as caught:
            await ask(handler, **options)
        self.assertIn(message, str(caught.exception))
        return caught.exception

    async def test_claude_contract(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            self.assertEqual(str(request.url), "https://api.anthropic.com/v1/messages")
            self.assertEqual(request.headers["x-api-key"], "top-secret")
            self.assertEqual(request.headers["anthropic-version"], "2023-06-01")
            self.assertEqual(body["model"], "claude-sonnet-5-5")
            self.assertEqual(body["system"], "System text")
            self.assertEqual(body["messages"], [{"role": "user", "content": "User text"}])
            self.assertEqual(body["output_config"]["format"], {"type": "json_schema", "schema": SCHEMA})
            self.assertEqual(body["output_config"]["effort"], "low")
            self.assertNotIn("top-secret", request.content.decode())
            return httpx.Response(200, json=claude_response())
        self.assertEqual(await ask(handler, provider="claude"), ANSWER)

    async def test_older_claude_models_are_not_sent_an_effort_they_refuse(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertNotIn("effort", json.loads(request.content)["output_config"])
            return httpx.Response(200, json=claude_response())
        self.assertEqual(await ask(handler, provider="claude", model="claude-haiku-4-5"), ANSWER)

    async def test_groq_contract(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            self.assertEqual(str(request.url), "https://api.groq.com/openai/v1/chat/completions")
            self.assertEqual(request.headers["Authorization"], "Bearer top-secret")
            self.assertEqual(body["model"], "qwen/qwen3.8-27b")
            self.assertEqual(body["response_format"], {"type": "json_schema", "json_schema": {"name": "explanations", "strict": True, "schema": SCHEMA}})
            self.assertEqual(body["reasoning_format"], "hidden")
            self.assertNotIn("top-secret", request.content.decode())
            return httpx.Response(200, json=groq_response())
        self.assertEqual(await ask(handler), ANSWER)

    async def test_other_groq_models_use_plain_json_mode(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            self.assertEqual(body["response_format"], {"type": "json_object"})
            self.assertNotIn("reasoning_format", body)
            return httpx.Response(200, json=groq_response())
        settings = ProviderSettings(provider="groq", api_key="top-secret", model="llama-3.3-70b-versatile")
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            self.assertEqual(await complete_json(settings, "System text", "User text", SCHEMA, client), ANSWER)

    async def test_missing_credits_are_named_and_the_key_is_not_logged(self) -> None:
        reply = {"type": "error", "error": {"type": "invalid_request_error", "message": "Your credit balance is too low. Key: top-secret"}}
        with contextlib.redirect_stdout(io.StringIO()) as log:
            error = await self.assert_fails(lambda request: httpx.Response(400, json=reply), "no credits left", provider="claude")
        self.assertIn("credit balance is too low", log.getvalue())
        self.assertNotIn("top-secret", log.getvalue() + str(error))

    async def test_unusable_claude_envelopes_fail(self) -> None:
        for payload in ({}, [], {"stop_reason": "max_tokens"}, {"stop_reason": "refusal", "content": []},
                        {"stop_reason": "schema_enforcement_failed"}, {"stop_reason": "end_turn", "content": [{"type": "text", "text": "not JSON"}]}):
            with self.subTest(payload=payload):
                await self.assert_fails(lambda request: httpx.Response(200, json=payload), provider="claude")

    async def test_unusable_groq_envelopes_fail(self) -> None:
        unfinished = groq_response()
        unfinished["choices"][0]["finish_reason"] = "length"
        for response in ({"text": "not json"}, {"json": {}}, {"json": []}, {"json": {"choices": []}},
                         {"json": {"choices": [{"message": {"content": "not json"}}]}}, {"json": unfinished}):
            with self.subTest(response=response):
                await self.assert_fails(lambda request: httpx.Response(200, **response))

    async def test_missing_key_does_not_call_network(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            self.fail("A missing key must fail before making a request")
        await self.assert_fails(handler, "API key is required", key="")

    async def test_status_errors_do_not_expose_the_response(self) -> None:
        for provider in ("claude", "groq"):
            for status, message in ((301, "unsuccessful"), (401, "authentication"), (403, "permission"), (400, "rejected the request (400)"), (404, "model"),
                                    (413, "limit"), (429, "quota"), (500, "unsuccessful")):
                with self.subTest(provider=provider, status=status):
                    error = await self.assert_fails(lambda request: httpx.Response(status, text="DO-NOT-EXPOSE", headers={"Location": "https://evil.example"}),
                                                    message, provider=provider)
                    self.assertNotIn("DO-NOT-EXPOSE", str(error))
                    self.assertNotIn("top-secret", str(error))

    async def test_key_whitespace_is_trimmed(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.headers["x-api-key"], "secret")
            return httpx.Response(200, json=claude_response())
        await ask(handler, provider="claude", key=" secret\n")

    async def test_timeout_hides_details(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("raw private details", request=request)
        self.assertNotIn("raw private details", str(await self.assert_fails(handler, "timed out")))

    async def test_oversized_response_is_rejected(self) -> None:
        await self.assert_fails(lambda request: httpx.Response(200, content=b"x" * (MAX_RESPONSE_BYTES + 1)), "size limit")

    async def test_redirects_are_not_followed_even_with_injected_client(self) -> None:
        calls: list[str] = []
        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return httpx.Response(302, headers={"Location": "http://10.0.0.1/private"})
        await self.assert_fails(handler, follow_redirects=True)
        self.assertEqual(len(calls), 1)

    def test_removed_providers_are_rejected(self):
        from pydantic import ValidationError
        for provider in ("openai", "gemini", "ollama"):
            with self.assertRaises(ValidationError):
                ProviderSettings(provider=provider)

    def test_factory_implements_strategy_interface(self) -> None:
        for name, provider_type in (("claude", ClaudeProvider), ("groq", GroqProvider)):
            provider = create_provider(ProviderSettings(provider=name))
            self.assertIsInstance(provider, provider_type)
            self.assertIsInstance(provider, LLMProvider)
        with self.assertRaises(ProviderError):
            create_provider(ProviderSettings(provider="mock"))


if __name__ == "__main__":
    unittest.main()
