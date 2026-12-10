"""Session isolation tests: concurrent nights with identical IDs never leak state."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from tests.conftest import make_session_start, make_transfer


@pytest.mark.asyncio
async def test_multiple_sessions_fully_isolated(client: httpx.AsyncClient) -> None:
    # Start two sessions with the EXACT same account_id A-1, customer_id C-1, counterparty X-1
    r_s1 = await client.post("/decide", json=make_session_start(
        "S-ISO-1",
        rules=[{
            "id": "R-FRZ", "priority": 1, "enabled": True,
            "text": "If the amount is 10000 Taka or more, decline it as account takeover, freeze the account, and don't check any further rules.",
        }],
    ))
    r_s2 = await client.post("/decide", json=make_session_start("S-ISO-2", rules=[]))
    assert r_s1.status_code == 200 and r_s2.status_code == 200

    # Freeze A-1 in S-ISO-1 and debit A-1 in S-ISO-2 simultaneously
    res1, res2 = await asyncio.gather(
        client.post("/decide", json=make_transfer("S-ISO-1", seq=2, amount=20000)),
        client.post("/decide", json=make_transfer("S-ISO-2", seq=2, amount=20000)),
    )
    assert res1.json()["decision"] == "DECLINE"
    assert res1.json()["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert res2.json()["decision"] == "APPROVE"
    assert res2.json()["balance_after"] == 80000

    # Next small transfer: S-ISO-1 is frozen; S-ISO-2 is unaffected!
    res1b, res2b = await asyncio.gather(
        client.post("/decide", json=make_transfer("S-ISO-1", seq=3, ts="2026-12-10T22:06:00+06:00", amount=500)),
        client.post("/decide", json=make_transfer("S-ISO-2", seq=3, ts="2026-12-10T22:06:00+06:00", amount=500)),
    )
    assert res1b.json()["decision"] == "DECLINE"
    assert res1b.json()["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert res2b.json()["decision"] == "APPROVE"
    assert res2b.json()["balance_after"] == 79500
