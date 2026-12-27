"""Phase 6 Cross-Conversation Confirmation Isolation & Conversation Management Tests."""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import httpx
import pytest

PORT = 18772
BASE = f"http://127.0.0.1:{PORT}"


@pytest.fixture(scope="module")
def live_phase6_conv():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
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
    try:
        for _ in range(40):
            try:
                if httpx.get(f"{BASE}/health", timeout=1.0, trust_env=False).status_code == 200:
                    break
            except Exception:
                time.sleep(0.25)
        else:
            raise RuntimeError("Phase 6 server failed to start")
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


def test_cross_conversation_and_missing_identifiers_blocked(live_phase6_conv):
    base, db_path = live_phase6_conv
    before = _order_count(db_path)
    with httpx.Client(base_url=base, trust_env=False, timeout=30) as c:
        tok = c.post(
            "/api/eval/token",
            json={"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000},
        ).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # Two browser tabs sharing one account
        conv1 = c.post("/api/conversations", headers=hdr, json={"title": "Tab 1"}).json()["conversation_id"]
        conv2 = c.post("/api/conversations", headers=hdr, json={"title": "Tab 2"}).json()["conversation_id"]
        c.post("/api/add_to_cart?dish_id=D0001&quantity=1", headers=hdr)

        # Tab 1 previews & acknowledges
        events = [
            json.loads(l)
            for l in c.post("/api/chat", headers=hdr, json={"text": "preview", "conversation_id": conv1}).text.splitlines()
            if l.strip()
        ]
        pid1 = next(e["order_confirmation_required"]["prompt_id"] for e in events if "order_confirmation_required" in e)
        assert c.post("/api/chat/ack", headers=hdr, json={"prompt_id": pid1, "conversation_id": conv1}).status_code == 200

        # 1. CRITICAL FIX: {"text": "yes"} with NO prompt_id or conversation_id MUST NOT place order!
        r_missing = c.post("/api/chat", headers=hdr, json={"text": "yes"})
        assert "Placed" not in r_missing.text
        assert _order_count(db_path) == before

        # 2. {"text": "yes", "conversation_id": conv1} WITHOUT prompt_id MUST NOT place order!
        r_no_pid = c.post("/api/chat", headers=hdr, json={"text": "yes", "conversation_id": conv1})
        assert "Placed" not in r_no_pid.text
        assert _order_count(db_path) == before

        # 3. Tab 2 trying to ack or confirm Tab 1's prompt MUST fail!
        assert c.post("/api/chat/ack", headers=hdr, json={"prompt_id": pid1, "conversation_id": conv2}).status_code == 400
        r_tab2 = c.post("/api/chat", headers=hdr, json={"text": "yes", "prompt_id": pid1, "conversation_id": conv2})
        assert "Placed" not in r_tab2.text
        assert _order_count(db_path) == before

        # 4. Tab 1 with BOTH prompt_id & conversation_id places order!
        r_ok = c.post("/api/chat", headers=hdr, json={"text": "yes", "prompt_id": pid1, "conversation_id": conv1})
        assert _order_count(db_path) == before + 1


def test_conversation_crud_isolation_and_delete_preserves_orders(live_phase6_conv):
    base, _ = live_phase6_conv
    with httpx.Client(base_url=base, trust_env=False, timeout=30) as c:
        t1 = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}).json()["token"]
        t2 = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500}).json()["token"]
        h1 = {"Authorization": f"Bearer {t1}"}
        h2 = {"Authorization": f"Bearer {t2}"}

        conv = c.post("/api/conversations", headers=h1, json={"title": "Dinner"}).json()
        cid = conv["conversation_id"]
        c.post("/api/chat", headers=h1, json={"text": "something nice", "conversation_id": cid})

        assert c.get(f"/api/conversations/{cid}", headers=h1).status_code == 200
        assert c.get(f"/api/conversations/{cid}", headers=h2).status_code == 404
        assert c.get(f"/api/conversations/{cid}/messages", headers=h1).json()["total_count"] >= 2
        assert c.patch(f"/api/conversations/{cid}", headers=h1, json={"title": "Spicy Dinner"}).json()["title"] == "Spicy Dinner"
        assert c.delete(f"/api/conversations/{cid}", headers=h1).json()["deleted"] is True
        assert c.get(f"/api/conversations/{cid}", headers=h1).status_code == 404
