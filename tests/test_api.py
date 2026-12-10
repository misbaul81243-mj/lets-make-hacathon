"""API contract tests for GET /health and POST /decide across all 15 event types."""

from __future__ import annotations

import httpx
import pytest

from tests.conftest import make_customer, make_session_start, make_transfer


@pytest.mark.asyncio
async def test_health_endpoint(client: httpx.AsyncClient) -> None:
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_all_15_event_types(client: httpx.AsyncClient) -> None:
    cust = make_customer("C-1")
    accounts = [
        {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
        {"account_id": "A-2", "customer_id": "C-2", "balance": 50000},
    ]

    # 1. SESSION_START
    r = await client.post("/decide", json=make_session_start("S-ALL", accounts=accounts))
    assert r.status_code == 200
    assert r.json() == {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}

    # 2. LOGIN
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 2, "type": "LOGIN",
        "ts": "2026-12-10T22:01:00+06:00", "received_at": "2026-12-10T22:01:01+06:00",
        "customer": cust, "device_id": "D-1", "geo": "Dhaka", "success": True,
    })
    assert r.status_code == 200 and r.json()["decision"] == "ACK"

    # 3. DEVICE_CHANGE
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 3, "type": "DEVICE_CHANGE",
        "ts": "2026-12-10T22:02:00+06:00", "received_at": "2026-12-10T22:02:00+06:00",
        "customer": cust, "old_device_id": "D-1", "new_device_id": "D-2",
    })
    assert r.status_code == 200 and r.json()["decision"] == "ACK"

    # 4. SIM_SWAP
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 4, "type": "SIM_SWAP",
        "ts": "2026-12-10T22:03:00+06:00", "received_at": "2026-12-10T22:03:00+06:00",
        "customer": cust,
    })
    assert r.status_code == 200 and r.json()["decision"] == "ACK"

    # 5. PASSWORD_RESET
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 5, "type": "PASSWORD_RESET",
        "ts": "2026-12-10T22:04:00+06:00", "received_at": "2026-12-10T22:04:00+06:00",
        "customer": cust, "device_id": "D-2", "method": "SMS_OTP",
    })
    assert r.status_code == 200 and r.json()["decision"] == "ACK"

    # 6. BENEFICIARY_ADD
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 6, "type": "BENEFICIARY_ADD",
        "ts": "2026-12-10T22:05:00+06:00", "received_at": "2026-12-10T22:05:00+06:00",
        "customer": cust,
        "beneficiary": {"account_id": "X-9", "bank": "City Bank", "name": "Test Payee"},
    })
    assert r.status_code == 200 and r.json()["decision"] == "ACK"

    # 7. SALARY_CREDIT
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 7, "type": "SALARY_CREDIT",
        "ts": "2026-12-10T22:06:00+06:00", "received_at": "2026-12-10T22:06:00+06:00",
        "customer": cust, "account_id": "A-1", "amount": 20000, "source": "Acme Ltd",
    })
    assert r.status_code == 200
    assert r.json()["decision"] == "APPROVE"
    assert r.json()["balance_after"] == 120000
    assert "explanation" in r.json()

    # 8. REMITTANCE_IN
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 8, "type": "REMITTANCE_IN",
        "ts": "2026-12-10T22:07:00+06:00", "received_at": "2026-12-10T22:07:00+06:00",
        "customer": cust, "account_id": "A-1", "amount": 5000, "source_country": "AE",
    })
    assert r.status_code == 200 and r.json()["balance_after"] == 125000

    # 9. RULES_UPDATE
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 9, "type": "RULES_UPDATE",
        "ts": "2026-12-10T22:08:00+06:00", "received_at": "2026-12-10T22:08:00+06:00",
        "rules": {"version": "R-2", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []},
    })
    assert r.status_code == 200 and r.json()["decision"] == "ACK"

    # 10. TRANSFER
    r = await client.post("/decide", json=make_transfer(
        "S-ALL", 10, "2026-12-10T22:09:00+06:00", amount=5000, memo=None
    ))
    assert r.status_code == 200 and r.json()["balance_after"] == 120000

    # 11. MFS_CASHOUT
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 11, "type": "MFS_CASHOUT",
        "ts": "2026-12-10T22:10:00+06:00", "received_at": "2026-12-10T22:10:00+06:00",
        "customer": cust, "account_id": "A-1", "amount": 2000, "agent_id": "AG-1", "geo": "Dhaka",
    })
    assert r.status_code == 200 and r.json()["balance_after"] == 118000

    # 12. CARD_TXN
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 12, "type": "CARD_TXN",
        "ts": "2026-12-10T22:11:00+06:00", "received_at": "2026-12-10T22:11:00+06:00",
        "customer": cust, "account_id": "A-1", "amount": 1000, "card_id": "CARD-1",
        "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, "entry_mode": "POS",
    })
    assert r.status_code == 200 and r.json()["balance_after"] == 117000

    # 13. BILL_PAY
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 13, "type": "BILL_PAY",
        "ts": "2026-12-10T22:12:00+06:00", "received_at": "2026-12-10T22:12:00+06:00",
        "customer": cust, "account_id": "A-1", "amount": 500, "biller_category": "ELECTRICITY",
    })
    assert r.status_code == 200 and r.json()["balance_after"] == 116500

    # 14. ANALYST_VERDICT
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 14, "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T22:13:00+06:00", "received_at": "2026-12-10T22:13:00+06:00",
        "ref_seq": 10, "verdict": "LEGIT",
    })
    assert r.status_code == 200 and r.json()["decision"] == "ACK"

    # 15. SESSION_END
    r = await client.post("/decide", json={
        "session_id": "S-ALL", "seq": 15, "type": "SESSION_END",
        "ts": "2026-12-10T22:14:00+06:00", "received_at": "2026-12-10T22:14:00+06:00",
    })
    assert r.status_code == 200 and r.json()["decision"] == "ACK"
