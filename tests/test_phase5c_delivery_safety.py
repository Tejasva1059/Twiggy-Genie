"""Phase 5C Real HTTP Streaming, Interrupted-Response, and Confirmation Acknowledgement Integration Tests."""
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import httpx
import pytest

PORT = 18771
BASE = f"http://127.0.0.1:{PORT}"


def _start_server(db_path: str):
    env = os.environ.copy()
    env["DB"] = db_path
    env["MCP_URL"] = f"{BASE}/mcp"
    env["LLM_ENABLED"] = "false"
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(PORT)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(40):
        try:
            if httpx.get(f"{BASE}/health", timeout=1.0, trust_env=False).status_code == 200:
                return proc
        except Exception:
            time.sleep(0.25)
    proc.terminate()
    raise RuntimeError("Phase 5C server failed to start")


@pytest.fixture(scope="module")
def live_http_phase5c():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    proc = _start_server(db_path)
    try:
        yield BASE, db_path
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        for suffix in ("", "-wal", "-shm"):
            p = db_path + suffix
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass


def _order_count(db_path: str) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    finally:
        conn.close()


def _new_user_header(http: httpx.Client, budget: int = 5000) -> dict:
    tok = http.post(
        "/api/eval/token",
        json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": budget},
    ).json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def test_required_1_interrupted_stream_never_authorizes_order(live_http_phase5c):
    base, db_path = live_http_phase5c

    async def run():
        before = _order_count(db_path)
        async with httpx.AsyncClient(base_url=base, trust_env=False, timeout=30) as c:
            tok = (
                await c.post(
                    "/api/eval/token",
                    json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000},
                )
            ).json()["token"]
            hdr = {"Authorization": f"Bearer {tok}"}
            conv_id = (await c.post("/api/conversations", headers=hdr, json={})).json()["conversation_id"]
            await c.post("/api/add_to_cart?dish_id=D0001&quantity=1", headers=hdr)

            async with c.stream(
                "POST", "/api/chat", headers=hdr, json={"text": "preview", "conversation_id": conv_id}
            ) as resp:
                lines = resp.aiter_lines()
                await anext(lines)  # conversation_id
                second = await anext(lines)  # Processing...
                assert json.loads(second)["status"] == "Processing..."
                await resp.aclose()

            await asyncio.sleep(0.5)
            r_yes = await c.post("/api/chat", headers=hdr, json={"text": "yes", "conversation_id": conv_id})
            assert r_yes.status_code == 200
            assert "Placed" not in r_yes.text
            assert _order_count(db_path) == before

    asyncio.run(run())


def test_required_2_unacknowledged_preview_never_authorizes_order(live_http_phase5c):
    base, db_path = live_http_phase5c
    before = _order_count(db_path)
    with httpx.Client(base_url=base, trust_env=False, timeout=30) as c:
        hdr = _new_user_header(c)
        conv_id = c.post("/api/conversations", headers=hdr, json={}).json()["conversation_id"]
        c.post("/api/add_to_cart?dish_id=D0001&quantity=1", headers=hdr)
        prev_resp = c.post("/api/chat", headers=hdr, json={"text": "preview", "conversation_id": conv_id})
        events = [json.loads(l) for l in prev_resp.text.splitlines() if l.strip()]
        pid = next(e["order_confirmation_required"]["prompt_id"] for e in events if "order_confirmation_required" in e)

        r_yes = c.post("/api/chat", headers=hdr, json={"text": "yes", "prompt_id": pid, "conversation_id": conv_id})
        assert "Placed" not in r_yes.text
        assert _order_count(db_path) == before


def test_required_3_and_4_ack_flow_and_stale_cart_invalidation(live_http_phase5c):
    base, db_path = live_http_phase5c
    before = _order_count(db_path)
    with httpx.Client(base_url=base, trust_env=False, timeout=30) as c:
        hdr1 = _new_user_header(c)
        hdr2 = _new_user_header(c)
        conv_id = c.post("/api/conversations", headers=hdr1, json={}).json()["conversation_id"]
        c.post("/api/add_to_cart?dish_id=D0001&quantity=1", headers=hdr1)

        events = [
            json.loads(line)
            for line in c.post("/api/chat", headers=hdr1, json={"text": "preview", "conversation_id": conv_id}).text.splitlines()
            if line.strip()
        ]
        ev = next(e["order_confirmation_required"] for e in events if "order_confirmation_required" in e)
        pid = ev["prompt_id"]

        assert c.post("/api/chat/ack", headers=hdr1, json={"prompt_id": "bad", "conversation_id": conv_id}).status_code == 400
        assert c.post("/api/chat/ack", headers=hdr2, json={"prompt_id": pid, "conversation_id": conv_id}).status_code == 400

        ack = c.post("/api/chat/ack", headers=hdr1, json={"prompt_id": pid, "conversation_id": conv_id})
        assert ack.status_code == 200
        assert ack.json()["acknowledged"] is True

        # REQUIRED TEST 4: Modify cart after ack -> "yes" must NOT place stale order!
        c.post("/api/add_to_cart?dish_id=D0001&quantity=1", headers=hdr1)
        r_stale = c.post("/api/chat", headers=hdr1, json={"text": "yes", "prompt_id": pid, "conversation_id": conv_id})
        assert "Placed" not in r_stale.text
        assert _order_count(db_path) == before

        # REQUIRED TEST 3: Fresh preview -> ack -> explicit "yes" -> exactly 1 order!
        events2 = [
            json.loads(line)
            for line in c.post("/api/chat", headers=hdr1, json={"text": "preview", "conversation_id": conv_id}).text.splitlines()
            if line.strip()
        ]
        pid2 = next(e["order_confirmation_required"]["prompt_id"] for e in events2 if "order_confirmation_required" in e)
        assert c.post("/api/chat/ack", headers=hdr1, json={"prompt_id": pid2, "conversation_id": conv_id}).status_code == 200

        r_ok = c.post("/api/chat", headers=hdr1, json={"text": "yes", "prompt_id": pid2, "conversation_id": conv_id})
        ok_events = [json.loads(line) for line in r_ok.text.splitlines() if line.strip()]
        ok_reply = next(e["reply"] for e in ok_events if "reply" in e)
        assert "Placed · " in ok_reply
        assert _order_count(db_path) == before + 1

        assert c.post("/api/chat/ack", headers=hdr1, json={"prompt_id": pid2, "conversation_id": conv_id}).status_code == 400
        r_dup = c.post("/api/chat", headers=hdr1, json={"text": "yes", "prompt_id": pid2, "conversation_id": conv_id})
        assert "Placed" not in r_dup.text
        assert _order_count(db_path) == before + 1
