"""Phase 2 Authentication & Session Hardening Tests."""
import os
import time
import asyncio
import pytest
from fastapi.testclient import TestClient

os.environ["DB"] = ":memory:"
os.environ["LOGIN_RATE_LIMIT_MAX"] = "4"
os.environ["LOGIN_RATE_LIMIT_WINDOW_SECONDS"] = "60"

import main as m
from app.core.security import digest
from app.database.db import db_manager


@pytest.fixture
def client():
    return TestClient(m.app)


def test_signup_login_and_duplicate_conflict(client):
    payload = {
        "email": "  Alice@Example.COM ",
        "password": "StrongPassword123!",
        "diet": "veg",
        "allergens": ["peanut"],
        "city": "Bengaluru",
        "budget": 500,
    }
    r1 = client.post("/api/signup", json=payload)
    assert r1.status_code == 200
    assert "token" in r1.json()
    assert "password" not in r1.text

    # Duplicate normalized email
    r2 = client.post("/api/signup", json=payload | {"email": "alice@example.com"})
    assert r2.status_code == 409

    # Login succeeds
    r3 = client.post(
        "/api/login",
        json={"email": "ALICE@example.com", "password": "StrongPassword123!"},
    )
    assert r3.status_code == 200
    assert "token" in r3.json()


def test_signup_validation_and_login_rate_limit(client):
    bad_email = client.post(
        "/api/signup",
        json={
            "email": "not-an-email",
            "password": "StrongPassword123!",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert bad_email.status_code == 422

    short_pw = client.post(
        "/api/signup",
        json={
            "email": "bob@example.com",
            "password": "short",
            "diet": "veg",
            "allergens": [],
            "city": "Bengaluru",
            "budget": 500,
        },
    )
    assert short_pw.status_code == 422

    # Rate limit after 4 failed login attempts
    for _ in range(4):
        resp = client.post(
            "/api/login",
            json={"email": "nobody@example.com", "password": "WrongPassword123"},
        )
        assert resp.status_code == 401
    limited = client.post(
        "/api/login",
        json={"email": "nobody@example.com", "password": "WrongPassword123"},
    )
    assert limited.status_code == 429


def test_logout_logout_all_and_expired_token(client):
    signup = client.post(
        "/api/signup",
        json={
            "email": "sess@example.com",
            "password": "StrongPassword123!",
            "diet": "jain",
            "allergens": [],
            "city": "Mumbai",
            "budget": 600,
        },
    )
    t1 = signup.json()["token"]
    t2 = client.post(
        "/api/login",
        json={"email": "sess@example.com", "password": "StrongPassword123!"},
    ).json()["token"]
    t3 = client.post(
        "/api/login",
        json={"email": "sess@example.com", "password": "StrongPassword123!"},
    ).json()["token"]

    # Logout t1 only; t2 & t3 remain valid
    assert (
        client.post("/api/logout", headers={"Authorization": f"Bearer {t1}"}).status_code
        == 200
    )
    assert (
        client.get("/api/profile", headers={"Authorization": f"Bearer {t1}"}).status_code
        == 401
    )
    assert (
        client.get("/api/profile", headers={"Authorization": f"Bearer {t2}"}).status_code
        == 200
    )

    # Logout all via t2; t2 & t3 both revoked
    assert (
        client.post(
            "/api/logout-all", headers={"Authorization": f"Bearer {t2}"}
        ).status_code
        == 200
    )
    assert (
        client.get("/api/profile", headers={"Authorization": f"Bearer {t2}"}).status_code
        == 401
    )
    assert (
        client.get("/api/profile", headers={"Authorization": f"Bearer {t3}"}).status_code
        == 401
    )

    # Expired token rejected
    t4 = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500},
    ).json()["token"]
    with db_manager.transaction() as conn:
        conn.execute(
            "UPDATE sessions SET expiry=? WHERE hash=?",
            (time.time() - 10, digest(t4)),
        )
    assert (
        client.get("/api/profile", headers={"Authorization": f"Bearer {t4}"}).status_code
        == 401
    )


def test_eval_token_fresh_users_all_diets_and_cities(client):
    diets = ["veg", "jain", "eggetarian", "nonveg"]
    cities = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"]
    tokens = set()
    for i, city in enumerate(cities):
        r = client.post(
            "/api/eval/token",
            json={
                "diet": diets[i % len(diets)],
                "allergens": ["peanut"],
                "city": city,
                "budget": 500,
            },
        )
        assert r.status_code == 200
        tok = r.json()["token"]
        assert tok not in tokens
        tokens.add(tok)
        prof = client.get("/api/profile", headers={"Authorization": f"Bearer {tok}"})
        assert prof.status_code == 200
        assert prof.json()["city"] == city
