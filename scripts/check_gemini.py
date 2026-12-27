"""Phase 5 Gemini Connection Verification Script (minimal tokens, no key exposure)."""
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from google import genai
from google.genai import types
from app.core.config import settings


def _classify_error(exc: Exception) -> str:
    msg = str(exc).lower()
    if "api_key" in msg or "api key" in msg or "401" in msg or "403" in msg or "permission" in msg:
        return "AUTHENTICATION_OR_KEY_ERROR"
    if "429" in msg or "quota" in msg or "resource_exhausted" in msg:
        return "QUOTA_EXCEEDED"
    if "404" in msg or "not found" in msg or "unsupported" in msg:
        return "MODEL_UNAVAILABLE_OR_UNSUPPORTED"
    if "timeout" in msg or "timed out" in msg:
        return "NETWORK_TIMEOUT"
    return f"PROVIDER_ERROR ({type(exc).__name__})"


async def main():
    has_key = bool(settings.gemini_api_key)
    print(f"API key configured: {'YES' if has_key else 'NO'}")
    print(f"Provider name: {settings.llm_provider}")
    print(f"Configured model: {settings.gemini_model}")
    if not has_key:
        print("Connection status: FAILED (NO_API_KEY)")
        return 1

    client = genai.Client(api_key=settings.gemini_api_key)
    model = settings.gemini_model

    # 1. Minimal async request + latency
    t0 = time.perf_counter()
    try:
        resp = await client.aio.models.generate_content(
            model=model,
            contents="Reply with one word: OK",
            config=types.GenerateContentConfig(max_output_tokens=16, temperature=0.0),
        )
        lat = (time.perf_counter() - t0) * 1000
        print(f"Connection status: OK ({lat:.1f} ms) | reply={resp.text.strip()!r}")
    except Exception as exc:
        print(f"Connection status: FAILED | {_classify_error(exc)} | {str(exc)[:180]}")
        return 1

    # 2. Native function calling check (read-only harmless tool)
    ping_decl = types.FunctionDeclaration(
        name="ping_kitchen",
        description="Read-only health check returning kitchen status.",
        parameters_json_schema={
            "type": "object",
            "properties": {"city": {"type": "string"}},
            "required": ["city"],
        },
    )
    try:
        fc_resp = await client.aio.models.generate_content(
            model=model,
            contents="Check kitchen status for Bengaluru using ping_kitchen.",
            config=types.GenerateContentConfig(
                tools=[types.Tool(function_declarations=[ping_decl])],
                max_output_tokens=64,
                temperature=0.0,
            ),
        )
        calls = fc_resp.function_calls or []
        print(f"Function calling status: {'OK' if calls else 'NO_CALL'} (calls={[c.name for c in calls]})")
    except Exception as exc:
        print(f"Function calling status: FAILED | {_classify_error(exc)}")

    # 3. Streaming check
    try:
        chunks = 0
        async for chunk in await client.aio.models.generate_content_stream(
            model=model,
            contents="Say hi in 2 words.",
            config=types.GenerateContentConfig(max_output_tokens=16, temperature=0.0),
        ):
            if chunk.text:
                chunks += 1
        print(f"Streaming status: OK (chunks={chunks})")
    except Exception as exc:
        print(f"Streaming status: FAILED | {_classify_error(exc)}")

    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
