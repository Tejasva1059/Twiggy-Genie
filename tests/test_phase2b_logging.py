"""Phase 2B Logging Sanitization & Secret Redaction Tests."""
import logging
import os
import pytest
from fastapi.testclient import TestClient

os.environ["DB"] = ":memory:"

import main as m
from app.core.logging import RedactingFilter


def test_redacting_filter_strips_sensitive_values():
    filt = RedactingFilter()
    rec = logging.LogRecord(
        name="twiggy",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Auth header Bearer secret_tok_123 password=MySecretPass confirmation_id=cid_abc123",
        args=(),
        exc_info=None,
    )
    filt.filter(rec)
    assert "secret_tok_123" not in rec.msg
    assert "MySecretPass" not in rec.msg
    assert "cid_abc123" not in rec.msg
    assert "[REDACTED]" in rec.msg


def test_sensitive_data_absent_from_captured_logs(caplog):
    client = TestClient(m.app)
    secret_pw = "SuperSecretPassword99!"
    with caplog.at_level(logging.DEBUG):
        signup = client.post(
            "/api/signup",
            json={
                "email": "logcheck@example.com",
                "password": secret_pw,
                "diet": "veg",
                "allergens": [],
                "city": "Bengaluru",
                "budget": 500,
            },
        )
        assert signup.status_code == 200
        tok = signup.json()["token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        client.post("/api/add_to_cart?dish_id=D0001", headers=hdr)
        cid = client.post("/api/preview_order", headers=hdr).json()["confirmation_id"]
        placed = client.post("/api/place_order", headers=hdr, json={"confirmation_id": cid})
        assert placed.status_code == 200

    joined = "\n".join(r.getMessage() for r in caplog.records)
    assert secret_pw not in joined
    assert tok not in joined
    assert cid not in joined
