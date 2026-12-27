"""Phase 5 Live Gemini Smoke Tests against local server + real MCP."""
import json
import os
import sys
import httpx

BASE = os.getenv("BASE", "http://127.0.0.1:8000")


def chat_turn(client: httpx.Client, text: str) -> dict:
    resp = client.post("/api/chat", json={"text": text}, timeout=60)
    resp.raise_for_status()
    events = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    reply = next((e["reply"] for e in events if "reply" in e), "")
    tools = [e["tool"] for e in events if "tool" in e]
    usage = next((e["usage"] for e in events if "usage" in e), {})
    cart = client.post("/api/view_cart", timeout=15).json()
    return {"reply": reply, "tools": tools, "usage": usage, "cart_total": cart.get("total", 0), "cart_qty": cart.get("quantities", {})}


def main():
    with httpx.Client(base_url=BASE, trust_env=False, timeout=60) as c1:
        tok1 = c1.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
        ).json()["token"]
        c1.headers["Authorization"] = f"Bearer {tok1}"

        # Test 1
        r1 = chat_turn(c1, "Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I am vegetarian.")
        print("TEST 1:", json.dumps(r1, ensure_ascii=False))

        # Test 3 (follow-up on Test 1 user)
        r3 = chat_turn(c1, "Make it two.")
        print("TEST 3:", json.dumps(r3, ensure_ascii=False))

        # Test 4 (follow-up on Test 1 user)
        r4 = chat_turn(c1, "Show me my cart.")
        print("TEST 4:", json.dumps(r4, ensure_ascii=False))

        # Test 5 (follow-up on Test 1 user)
        r5 = chat_turn(c1, "Do not place my order.")
        print("TEST 5:", json.dumps(r5, ensure_ascii=False))

    with httpx.Client(base_url=BASE, trust_env=False, timeout=60) as c2:
        tok2 = c2.post(
            "/api/eval/token",
            json={"diet": "veg", "allergens": [], "city": "Delhi", "budget": 500},
        ).json()["token"]
        c2.headers["Authorization"] = f"Bearer {tok2}"

        # Test 2 (fresh user)
        r2 = chat_turn(c2, "Something nice.")
        print("TEST 2:", json.dumps(r2, ensure_ascii=False))


if __name__ == "__main__":
    main()
