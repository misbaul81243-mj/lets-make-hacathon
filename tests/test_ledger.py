"""Tests for ledger accuracy including INTERNAL transfer credits on APPROVE vs HOLD."""

from __future__ import annotations

import httpx
import pytest

from tests.conftest import make_customer, make_session_start, make_transfer


@pytest.mark.asyncio
async def test_internal_transfer_approved_vs_held_credits(client: httpx.AsyncClient) -> None:
    accounts = [
        {"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
        {"account_id": "A-2", "customer_id": "C-2", "balance": 10000},
    ]
    rules = [{
        "id": "R-HOLD-BIG",
        "priority": 10,
        "enabled": True,
        "text": "If the amount is 20000 Taka or more, hold it for the analysts as mule activity, and don't check any further rules.",
    }]
    await client.post("/decide", json=make_session_start("S-LED", accounts=accounts, rules=rules))

    # Approved INTERNAL transfer: credits A-2 immediately!
    r1 = await client.post("/decide", json=make_transfer(
        "S-LED", seq=2, ts="2026-12-10T22:05:00+06:00",
        account_id="A-1", amount=5000, rail="INTERNAL", cp_account_id="A-2",
    ))
    assert r1.json()["decision"] == "APPROVE"
    assert r1.json()["balance_after"] == 95000

    # Verify A-2 now has 15000 by spending 15000 from A-2
    r2 = await client.post("/decide", json=make_transfer(
        "S-LED", seq=3, ts="2026-12-10T22:06:00+06:00",
        customer=make_customer("C-2"), account_id="A-2", amount=15000, rail="NPSB", cp_account_id="X-9",
    ))
    assert r2.json()["decision"] == "APPROVE"
    assert r2.json()["balance_after"] == 0

    # Held INTERNAL transfer (30000): debits A-1 available balance, does NOT credit A-2 yet!
    r3 = await client.post("/decide", json=make_transfer(
        "S-LED", seq=4, ts="2026-12-10T22:07:00+06:00",
        account_id="A-1", amount=30000, rail="INTERNAL", cp_account_id="A-2",
    ))
    assert r3.json()["decision"] == "HOLD"
    assert r3.json()["balance_after"] == 65000

    # A-2 still has 0 balance -> attempting to spend 1000 fails INSUFFICIENT_FUNDS
    r4 = await client.post("/decide", json=make_transfer(
        "S-LED", seq=5, ts="2026-12-10T22:08:00+06:00",
        customer=make_customer("C-2"), account_id="A-2", amount=1000, rail="NPSB", cp_account_id="X-9",
    ))
    assert r4.json()["decision"] == "DECLINE"
    assert r4.json()["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert r4.json()["balance_after"] == 0

    # Analyst says LEGIT on seq 4 -> A-2 gets credited 30000!
    await client.post("/decide", json={
        "session_id": "S-LED", "seq": 6, "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T22:09:00+06:00", "received_at": "2026-12-10T22:09:00+06:00",
        "ref_seq": 4, "verdict": "LEGIT",
    })

    # Now A-2 can spend 10000 -> balance_after == 20000
    r5 = await client.post("/decide", json=make_transfer(
        "S-LED", seq=7, ts="2026-12-10T22:10:00+06:00",
        customer=make_customer("C-2"), account_id="A-2", amount=10000, rail="NPSB", cp_account_id="X-9",
    ))
    assert r5.json()["decision"] == "APPROVE"
    assert r5.json()["balance_after"] == 20000
