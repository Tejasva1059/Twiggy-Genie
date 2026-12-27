"""Asynchronous Google Gemini client using the official google-genai SDK."""
import asyncio
import time
from typing import AsyncIterator
from google import genai
from google.genai import types
from app.ai.exceptions import (
    AIAuthError,
    AIProviderError,
    AIQuotaError,
    AITimeoutError,
    AIUnavailableError,
)
from app.ai.provider import LLMProvider
from app.ai.usage_tracker import UsageRecord
from app.core.config import settings
from app.core.logging import logger


def _classify_gemini_error(exc: Exception) -> AIProviderError:
    msg = str(exc).lower()
    if "api_key" in msg or "api key" in msg or "401" in msg or "403" in msg or "permission" in msg:
        return AIAuthError("Gemini authentication failed")
    if "429" in msg or "quota" in msg or "resource_exhausted" in msg:
        return AIQuotaError("Gemini free-tier quota or rate limit exceeded")
    if "timeout" in msg or "timed out" in msg or isinstance(exc, asyncio.TimeoutError):
        return AITimeoutError("Gemini request timed out")
    if "404" in msg or "not found" in msg or "unsupported" in msg:
        return AIUnavailableError(f"Configured model '{settings.gemini_model}' is unavailable")
    return AIProviderError(f"Gemini provider error ({type(exc).__name__})")


def _is_daily_quota_exhausted(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(k in msg for k in ("per day", "daily", "free_tier_requests", "quota exceeded"))


class GeminiClient(LLMProvider):
    """Async Gemini client with bounded retries, streaming, and thought-signature preservation."""

    def __init__(self, api_key: str | None = None, model: str | None = None):
        self._api_key = (api_key if api_key is not None else settings.gemini_api_key).strip()
        self._model = (model if model is not None else settings.gemini_model).strip()
        if not self._api_key:
            raise AIAuthError("GEMINI_API_KEY is not configured")
        self._client = genai.Client(api_key=self._api_key)

    def _build_config(
        self, system_instruction: str, tools: list[types.Tool]
    ) -> types.GenerateContentConfig:
        return types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=tools if tools else None,
            temperature=settings.llm_temperature,
            max_output_tokens=settings.llm_max_output_tokens,
        )

    async def generate(
        self,
        contents: list[types.Content],
        system_instruction: str,
        tools: list[types.Tool],
        usage: UsageRecord,
    ) -> types.GenerateContentResponse:
        usage.model = self._model
        config = self._build_config(system_instruction, tools)
        max_retries = max(0, settings.llm_max_retries)

        for attempt in range(max_retries + 1):
            t0 = time.perf_counter()
            try:
                resp = await asyncio.wait_for(
                    self._client.aio.models.generate_content(
                        model=self._model,
                        contents=contents,
                        config=config,
                    ),
                    timeout=settings.llm_request_timeout_seconds,
                )
                usage.add_gemini_usage(
                    getattr(resp, "usage_metadata", None),
                    (time.perf_counter() - t0) * 1000.0,
                )
                return resp
            except Exception as exc:
                classified = _classify_gemini_error(exc)
                if isinstance(classified, (AIAuthError, AIUnavailableError)) or (
                    isinstance(classified, AIQuotaError) and _is_daily_quota_exhausted(exc)
                ):
                    usage.provider_error = type(classified).__name__
                    raise classified from exc
                if attempt >= max_retries:
                    usage.provider_error = type(classified).__name__
                    raise classified from exc
                backoff = min(4.0, 0.75 * (2**attempt))
                logger.warning(
                    "Gemini call retry %d/%d after %s",
                    attempt + 1,
                    max_retries,
                    type(classified).__name__,
                )
                await asyncio.sleep(backoff)

        raise AIProviderError("Gemini request failed after retries")

    async def generate_stream(
        self,
        contents: list[types.Content],
        system_instruction: str,
        tools: list[types.Tool],
        usage: UsageRecord,
    ) -> AsyncIterator[types.GenerateContentResponse]:
        usage.model = self._model
        config = self._build_config(system_instruction, tools)
        t0 = time.perf_counter()
        timeout_s = max(1.0, float(settings.llm_request_timeout_seconds))
        deadline = time.monotonic() + timeout_s
        last_usage = None
        stream = None
        stage = "stream_init"
        try:
            rem = max(0.05, deadline - time.monotonic())
            stream = await asyncio.wait_for(
                self._client.aio.models.generate_content_stream(
                    model=self._model,
                    contents=contents,
                    config=config,
                ),
                timeout=rem,
            )
            stage = "stream_iteration"
            stream_iter = stream.__aiter__()
            while True:
                rem = deadline - time.monotonic()
                if rem <= 0:
                    raise asyncio.TimeoutError("Gemini stream iteration timed out")
                try:
                    chunk = await asyncio.wait_for(stream_iter.__anext__(), timeout=rem)
                except StopAsyncIteration:
                    break
                if getattr(chunk, "usage_metadata", None) is not None:
                    last_usage = chunk.usage_metadata
                yield chunk
            usage.add_gemini_usage(last_usage, (time.perf_counter() - t0) * 1000.0)
        except Exception as exc:
            classified = _classify_gemini_error(exc)
            if isinstance(classified, AITimeoutError):
                usage.timeout_stage = stage
                usage.usage_status = "unknown"
            usage.provider_error = type(classified).__name__
            raise classified from exc
        finally:
            if stream is not None:
                aclose = getattr(stream, "aclose", None)
                if callable(aclose):
                    try:
                        await aclose()
                    except Exception:
                        pass
                else:
                    close = getattr(stream, "close", None)
                    if callable(close):
                        try:
                            close()
                        except Exception:
                            pass
