"""Phase 9B.3: Regression tests for arbitrary, multi-word, overlapping, ID-based, duplicate, and unknown group allergy declarations."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import httpx
import pytest


@pytest.fixture(scope="module")
def live_p9b3():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    db_file = os.path.join(tempfile.gettempdir(), f"twiggy_p9b3_{port}.db")
    for ext in ("", "-wal", "-shm"):
        if os.path.exists(db_file + ext):
            os.remove(db_file + ext)
    env = os.environ.copy()
    env["DB"] = db_file
    env["MCP_URL"] = f"http://127.0.0.1:{port}/mcp"
    env["LLM_ENABLED"] = "false"
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(port)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            if httpx.get(f"{base_url}/health", timeout=1.0).status_code == 200:
                break
        except Exception:
            time.sleep(0.25)
    yield base_url
    proc.terminate()
    proc.wait(timeout=5)
    for ext in ("", "-wal", "-shm"):
        if os.path.exists(db_file + ext):
            try:
                os.remove(db_file + ext)
            except OSError:
                pass


def _chat(c: httpx.Client, hdr: dict, text: str) -> str:
    r = c.post("/api/chat", headers=hdr, json={"text": text})
    assert r.status_code == 200
    evs = [json.loads(ln) for ln in r.text.splitlines() if ln.strip()]
    return next((e["reply"] for e in evs if "reply" in e), "")


@pytest.mark.parametrize(
    "group_name",
    ["Friends", "College Team", "Office Party", "Weekend Meetup"],
)
def test_p9b3_arbitrary_group_names_protected_without_touching_other_group(live_p9b3, group_name):
    with httpx.Client(base_url=live_p9b3, trust_env=False, timeout=20) as c:
        tok = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        g_target = c.post("/api/groups", headers=hdr, json={"name": group_name, "group_budget": 3000}).json()["group"]["group_id"]
        g_other = c.post("/api/groups", headers=hdr, json={"name": "Dinner", "group_budget": 3000}).json()["group"]["group_id"]

        c.post(f"/api/groups/{g_target}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})
        c.post(f"/api/groups/{g_other}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})

        cid_target = c.post(f"/api/groups/{g_target}/preview", headers=hdr).json()["confirmation_id"]
        reply = _chat(c, hdr, f"I am allergic to peanuts in my {group_name} group.")
        assert group_name.lower() in reply.lower()

        assert c.post(f"/api/groups/{g_target}/place_order", headers=hdr, json={"confirmation_id": cid_target}).status_code == 400
        assert c.post(f"/api/groups/{g_target}/preview", headers=hdr).status_code == 400
        # Unrelated Dinner group remains untouched
        assert c.post(f"/api/groups/{g_other}/preview", headers=hdr).status_code == 200
        assert c.get("/api/orders", headers=hdr).json()["total_count"] == 0


def test_p9b3_overlapping_group_names_family_dinner_vs_dinner(live_p9b3):
    with httpx.Client(base_url=live_p9b3, trust_env=False, timeout=20) as c:
        tok = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        g_fam = c.post("/api/groups", headers=hdr, json={"name": "Family Dinner", "group_budget": 3000}).json()["group"]["group_id"]
        g_din = c.post("/api/groups", headers=hdr, json={"name": "Dinner", "group_budget": 3000}).json()["group"]["group_id"]
        c.post(f"/api/groups/{g_fam}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})
        c.post(f"/api/groups/{g_din}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})

        reply = _chat(c, hdr, "I am allergic to peanuts in my Family Dinner group.")
        assert "family dinner" in reply.lower()
        assert c.post(f"/api/groups/{g_fam}/preview", headers=hdr).status_code == 400
        assert c.post(f"/api/groups/{g_din}/preview", headers=hdr).status_code == 200


def test_p9b3_exact_group_id_precedence_and_duplicate_names(live_p9b3):
    with httpx.Client(base_url=live_p9b3, trust_env=False, timeout=20) as c:
        tok = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        g1 = c.post("/api/groups", headers=hdr, json={"name": "Friends", "group_budget": 3000}).json()["group"]["group_id"]
        g2 = c.post("/api/groups", headers=hdr, json={"name": "Friends", "group_budget": 3000}).json()["group"]["group_id"]
        c.post(f"/api/groups/{g1}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})
        c.post(f"/api/groups/{g2}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})

        # Exact ID targets only g2 (precedence over duplicate name)
        _chat(c, hdr, f"I am allergic to peanuts in my {g2} group.")
        assert c.post(f"/api/groups/{g2}/preview", headers=hdr).status_code == 400
        assert c.post(f"/api/groups/{g1}/preview", headers=hdr).status_code == 200

        # Duplicate name without ID protects both and asks clarification with both IDs
        r_dup = _chat(c, hdr, "Avoid dairy in my Friends group.")
        assert g1 in r_dup and g2 in r_dup


def test_p9b3_unknown_group_name_and_personal_plus_groups(live_p9b3):
    with httpx.Client(base_url=live_p9b3, trust_env=False, timeout=20) as c:
        tok = c.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 5000}).json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        c.post("/api/add_to_cart?dish_id=D0010&quantity=1", headers=hdr)
        g1 = c.post("/api/groups", headers=hdr, json={"name": "Friends", "group_budget": 3000}).json()["group"]["group_id"]
        g2 = c.post("/api/groups", headers=hdr, json={"name": "Office Party", "group_budget": 3000}).json()["group"]["group_id"]
        c.post(f"/api/groups/{g1}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})
        c.post(f"/api/groups/{g2}/cart", headers=hdr, json={"dish_id": "D0010", "quantity": 1})

        # Unknown group name protects all populated carts/groups and asks clarification
        _chat(c, hdr, "I am allergic to peanuts in my Unicorn group.")
        assert c.post("/api/preview_order", headers=hdr).status_code == 400
        assert c.post(f"/api/groups/{g1}/preview", headers=hdr).status_code == 400
        assert c.post(f"/api/groups/{g2}/preview", headers=hdr).status_code == 400
        assert c.get("/api/orders", headers=hdr).json()["total_count"] == 0
