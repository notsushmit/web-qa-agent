"""Provider adapters. Each turns messages into one reply or a classified ProviderError."""

import asyncio
import contextlib
import os
import re
from typing import Protocol

from pydantic import BaseModel

from web_qa_agent.llm.config import ChainEntry
from web_qa_agent.llm.errors import ProviderError
from web_qa_agent.llm.types import Message, RawReply


class Provider(Protocol):
    def available(self) -> bool: ...

    async def generate(
        self, entry: ChainEntry, messages: list[Message], schema: type[BaseModel]
    ) -> RawReply: ...


def _network_errors() -> tuple[type[BaseException], ...]:
    """Transport failures: the request may never have reached the provider."""
    found: list[type[BaseException]] = [ConnectionError, OSError]
    for module in ("httpx", "httpx2"):
        with contextlib.suppress(ImportError, AttributeError):
            found.append(__import__(module).TransportError)
    return tuple(found)


NETWORK_ERRORS = _network_errors()


def _seconds(value: str | None) -> float | None:
    """Parse '12s', '1.5s' or '12' into seconds."""
    if not value:
        return None
    match = re.match(r"^\s*([\d.]+)\s*s?\s*$", str(value))
    return float(match.group(1)) if match else None


def classify_gemini(code: int, details) -> ProviderError:
    error = details.get("error", {}) if isinstance(details, dict) else {}
    message = str(error.get("message", ""))[:300]
    retry_after, per_day, quota_ids = None, False, []
    for item in error.get("details", []) or []:
        kind = str(item.get("@type", ""))
        if kind.endswith("RetryInfo"):
            retry_after = _seconds(item.get("retryDelay"))
        if kind.endswith("QuotaFailure"):
            for violation in item.get("violations", []) or []:
                quota_ids.append(str(violation.get("quotaId", "")))
                if "PerDay" in quota_ids[-1]:
                    per_day = True
    if code == 429:
        # Only a per-day quota id means the model is used up until midnight Pacific. A per-minute
        # quota, or a 429 without details, is temporary: wait or fall back, but keep the entry.
        kind = "quota_exhausted" if per_day else "rate_limit"
        quota = ",".join(quota_ids) or "no quota id"
        wait = f", retry after {retry_after:g}s" if retry_after else ""
        return ProviderError(kind, f"429 [{quota}{wait}] {message[:120]}", retry_after)
    if code >= 500:
        return ProviderError("server", f"{code} {message}", retry_after)
    if code in (401, 403):
        return ProviderError("auth", f"{code} {message}")
    return ProviderError("bad_request", f"{code} {message}")


class GeminiProvider:
    """Gemini API, which serves both Gemini and Gemma models."""

    def __init__(self, api_key: str | None = None):
        self._key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY")
        self._client = None

    def available(self) -> bool:
        return bool(self._key)

    def _get_client(self):
        if self._client is None:
            from google import genai
            from google.genai import types

            self._client = genai.Client(
                api_key=self._key,
                http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
            )
        return self._client

    async def generate(self, entry, messages, schema):
        from google.genai import errors, types

        system = "\n\n".join(m.content for m in messages if m.role == "system") or None
        contents = [
            types.Content(
                role="model" if m.role == "assistant" else "user",
                parts=[types.Part(text=m.content)],
            )
            for m in messages
            if m.role != "system"
        ]
        options = {
            "system_instruction": system,
            "max_output_tokens": entry.max_output_tokens,
            "temperature": 0,
        }
        if entry.structured_output:
            options["response_mime_type"] = "application/json"
            options["response_json_schema"] = schema.model_json_schema()
        if entry.thinking_level:
            options["thinking_config"] = types.ThinkingConfig(
                thinking_level=entry.thinking_level.upper()
            )
        try:
            response = await asyncio.wait_for(
                self._get_client().aio.models.generate_content(
                    model=entry.model,
                    contents=contents,
                    config=types.GenerateContentConfig(**options),
                ),
                timeout=entry.timeout_seconds,
            )
        except TimeoutError as error:
            raise ProviderError("timeout", f"no reply in {entry.timeout_seconds}s") from error
        except errors.APIError as error:
            raise classify_gemini(error.code, error.details) from None
        except NETWORK_ERRORS as error:
            raise ProviderError("network", f"connection failed: {type(error).__name__}") from error
        usage = response.usage_metadata
        return RawReply(
            text=response.text or "",
            input_tokens=(usage.prompt_token_count or 0) if usage else 0,
            output_tokens=(
                (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
                if usage
                else 0
            ),
        )


class GroqProvider:
    """Groq, optional: installed with the `groq` extra and used only when its key is set."""

    def __init__(self, api_key: str | None = None):
        self._key = api_key if api_key is not None else os.environ.get("GROQ_API_KEY")
        self._client = None

    def available(self) -> bool:
        if not self._key:
            return False
        try:
            import groq  # noqa: F401
        except ImportError:
            return False
        return True

    async def generate(self, entry, messages, schema):
        import groq

        if self._client is None:
            self._client = groq.AsyncGroq(api_key=self._key, max_retries=0)
        options = {"response_format": {"type": "json_object"}} if entry.structured_output else {}
        try:
            response = await self._client.chat.completions.create(
                model=entry.model,
                messages=[{"role": m.role, "content": m.content} for m in messages],
                max_tokens=entry.max_output_tokens,
                temperature=0,
                timeout=entry.timeout_seconds,
                **options,
            )
        except groq.APITimeoutError as error:
            raise ProviderError("timeout", "timed out") from error
        except groq.APIStatusError as error:
            status = error.status_code
            retry = _seconds(error.response.headers.get("retry-after"))
            if status == 429:
                raise ProviderError("rate_limit", "429", retry) from None
            if status >= 500:
                raise ProviderError("server", str(status), retry) from None
            kind = "auth" if status in (401, 403) else "bad_request"
            raise ProviderError(kind, str(status)) from None
        except groq.APIConnectionError as error:
            raise ProviderError("server", "connection failed") from error
        usage = response.usage
        return RawReply(
            text=response.choices[0].message.content or "",
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
        )


def default_providers() -> dict[str, Provider]:
    return {"gemini": GeminiProvider(), "groq": GroqProvider()}
