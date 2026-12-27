"""Phase 8A Playwright tests for Web Speech API voice ordering, TTS, permissions, and voice safety."""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_TMP_DIR = tempfile.mkdtemp(prefix="twiggy_p8a_e2e_")
os.environ["DB"] = os.path.join(_TMP_DIR, "e2e8a.db")
os.environ["LLM_ENABLED"] = "true"
os.environ["MCP_URL"] = "http://127.0.0.1:18767/mcp"

import httpx
import uvicorn
from google.genai import types
from playwright.sync_api import sync_playwright

import app.routes.chat as chat_route
import main as m
from app.ai.provider import LLMProvider

BASE_URL = "http://127.0.0.1:18767"
SHOT_DIR = Path("screenshots")
SHOT_DIR.mkdir(exist_ok=True)


class _VoiceMockProvider(LLMProvider):
    def _resp(self, part: types.Part) -> types.GenerateContentResponse:
        return types.GenerateContentResponse(
            candidates=[types.Candidate(content=types.Content(role="model", parts=[part]))]
        )

    async def generate(self, contents, system_instruction, tools, usage):
        has_tool = any(
            getattr(p, "function_response", None)
            for c in contents
            if c.role == "user" and c.parts
            for p in c.parts
        )
        if not has_tool:
            return self._resp(
                types.Part.from_function_call(
                    name="search_restaurants", args={"query": "paneer", "max_price": 300}
                )
            )
        return self._resp(
            types.Part.from_text(text="Here are **spicy** vegetarian paneer options under ₹300.")
        )

    async def generate_stream(self, contents, system_instruction, tools, usage):
        yield await self.generate(contents, system_instruction, tools, usage)


_SPEECH_MOCK_INIT = """
(() => {
  window.__spokenTexts = [];
  window.__speechCanceled = 0;
  window.__mockError = null;
  window.__activeRec = null;

  class MockSpeechRecognition {
    constructor() {
      this.lang = 'en-IN';
      this.interimResults = false;
      this.continuous = false;
      this.onresult = null;
      this.onerror = null;
      this.onend = null;
    }
    start() {
      window.__activeRec = this;
      if (window.__mockError) {
        const err = window.__mockError;
        window.__mockError = null;
        setTimeout(() => this.onerror && this.onerror({ error: err }), 50);
      }
    }
    stop() {
      this.onend && this.onend();
    }
    abort() {
      this.onend && this.onend();
    }
  }

  window.__emitSpeechResult = (text, isFinal = true) => {
    const rec = window.__activeRec;
    if (rec && rec.onresult) {
      rec.onresult({
        resultIndex: 0,
        results: [{ isFinal, 0: { transcript: text } }],
      });
    }
  };

  window.SpeechRecognition = MockSpeechRecognition;
  window.SpeechSynthesisUtterance = function(text) {
    this.text = text;
    this.lang = 'en-IN';
    this.onend = null;
    this.onerror = null;
  };
  Object.defineProperty(window, 'speechSynthesis', {
    configurable: true,
    value: {
      speak: (utt) => { window.__spokenTexts.push({ text: utt.text, lang: utt.lang }); },
      cancel: () => { window.__speechCanceled += 1; },
      getVoices: () => [{ lang: 'en-IN', name: 'Mock EN-IN' }, { lang: 'hi-IN', name: 'Mock HI-IN' }],
    },
  });
})();
"""


def _start_server():
    chat_route._agent._provider = _VoiceMockProvider()
    config = uvicorn.Config(m.app, host="127.0.0.1", port=18767, log_level="warning")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(40):
        try:
            if httpx.get(f"{BASE_URL}/health", timeout=1.0).status_code == 200:
                break
        except Exception:
            time.sleep(0.25)
    return server


def run_voice_playwright() -> dict[str, str]:
    server = _start_server()
    results: dict[str, str] = {}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)

            # 1. Mocked Web Speech API tests
            ctx = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx.add_init_script(_SPEECH_MOCK_INIT)
            page = ctx.new_page()
            page.goto(BASE_URL, wait_until="networkidle")
            page.get_by_role("tab", name="Demo Mode").click()
            page.get_by_role("button", name="Start Demo Session").click()
            page.get_by_text("What are you craving today?").wait_for(timeout=10000)

            # Start listening -> animated indicator & language en-IN
            page.get_by_role("button", name="Start voice input").click()
            page.get_by_text("Listening (en-IN)…").wait_for(timeout=5000)
            page.screenshot(path=str(SHOT_DIR / "11_voice_listening.png"))

            # Emit transcript -> populates editable input WITHOUT auto-submitting or placing order
            page.evaluate("() => window.__emitSpeechResult('Show me spicy paneer under 300', true)")
            composer = page.get_by_label("Chat message")
            assert composer.input_value() == "Show me spicy paneer under 300"
            assert page.locator("div.bg-\\[\\#17212B\\]").count() == 0  # Not auto-sent!
            page.get_by_role("button", name="Stop voice input").click()
            page.screenshot(path=str(SHOT_DIR / "12_voice_transcript_ready.png"))
            results["voice_stt_editable_no_autosubmit"] = "PASS"

            # Deliberate user submit -> TTS Read aloud & Stop speaking
            page.get_by_role("button", name="Send message").click()
            page.get_by_role("button", name="Read aloud").first.wait_for(timeout=15000)
            page.get_by_role("button", name="Read aloud").first.click()
            spoken = page.evaluate("() => window.__spokenTexts")
            assert len(spoken) == 1
            assert "**" not in spoken[0]["text"]
            page.get_by_role("button", name="Stop speaking").first.click()
            assert page.evaluate("() => window.__speechCanceled") >= 2
            results["voice_tts_playback_and_stop"] = "PASS"

            # Switch to hi-IN & verify permission denied handling
            page.get_by_role("button", name="Toggle voice language").click()
            assert page.get_by_role("button", name="Toggle voice language").inner_text().strip() == "HI"
            page.evaluate("() => { window.__mockError = 'not-allowed'; }")
            page.get_by_role("button", name="Start voice input").click()
            page.get_by_text("Microphone permission denied").wait_for(timeout=5000)
            results["voice_permission_denied"] = "PASS"

            # Voice safety: speaking "yes" does NOT place an order
            page.get_by_role("button", name="Dismiss voice error").click()
            page.evaluate("() => window.__mockError = null")
            page.get_by_role("button", name="Start voice input").click()
            page.evaluate("() => window.__emitSpeechResult('yes', true)")
            page.get_by_role("button", name="Stop voice input").click()
            assert page.evaluate("async () => (await (await fetch('/api/orders', { headers: { Authorization: 'Bearer ' + sessionStorage.getItem('twiggy_token') } })).json()).total_count") == 0
            results["voice_safety_no_auto_order"] = "PASS"
            ctx.close()

            # 2. Unsupported browser fallback
            ctx_unsup = browser.new_context(viewport={"width": 1440, "height": 900})
            ctx_unsup.add_init_script("delete window.SpeechRecognition; delete window.webkitSpeechRecognition;")
            p2 = ctx_unsup.new_page()
            p2.goto(BASE_URL, wait_until="networkidle")
            p2.get_by_role("tab", name="Demo Mode").click()
            p2.get_by_role("button", name="Start Demo Session").click()
            p2.get_by_text("What are you craving today?").wait_for(timeout=10000)
            p2.get_by_role("button", name="Start voice input").click()
            p2.get_by_text("Voice input is not supported in this browser").wait_for(timeout=5000)
            results["voice_unsupported_fallback"] = "PASS"
            ctx_unsup.close()

            browser.close()
    finally:
        server.should_exit = True
    return results


if __name__ == "__main__":
    res = run_voice_playwright()
    for k, v in res.items():
        print(f"{k}: {v}")
