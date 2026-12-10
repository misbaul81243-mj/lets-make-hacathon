"""Tests for ANALYST_VERDICT behavior (Problem Statement §10.4)."""

from __future__ import annotations

import httpx
import pytest

from tests.conftest import make_session_start, make_transfer


@pytest.mark.asyncio
async def test_analyst_fraud_verdict_marks_confirmed_fraud_even_on_approved_transfer(client: httpx.AsyncClient) -> None:
    rules = [{
        "id": "R-CONFIRMED",
        "priority": 10,
        "enabled": True,
        "text": "If the payee is a confirmed fraudster, decline it as mule activity, and don't check any further rules.",
    }]
    await client.post("/decide", json=make_session_start("S-ANA", rules=rules))

    # First transfer to X-BAD is APPROVED (not yet confirmed fraud)
    r1 = await client.post("/decide", json=make_transfer("S-ANA", seq=2, amount=10000, cp_account_id="X-BAD"))
    assert r1.json()["decision"] == "APPROVE"
    assert r1.json()["balance_after"] == 90000
    assert r1.json()["facts"]["counterparty.confirmed_fraud"] is False

    # Analyst sends FRAUD verdict on approved seq=2 -> no balance refund, BUT X-BAD becomes confirmed_fraud!
    r2 = await client.post("/decide", json={
        "session_id": "S-ANA", "seq": 3, "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T22:06:00+06:00", "received_at": "2026-12-10T22:06:00+06:00",
        "ref_seq": 2, "verdict": "FRAUD",
    })
    assert r2.json()["decision"] == "ACK"

    # Next transfer to X-BAD is DECLINED because counterparty.confirmed_fraud is now True!
    r3 = await client.post("/decide", json=make_transfer("S-ANA", seq=4, ts="2026-12-10T22:07:00+06:00", amount=5000, cp_account_id="X-BAD"))
    assert r3.json()["decision"] == "DECLINE"
    assert r3.json()["matched_rules"] == ["R-CONFIRMED"]
    assert r3.json()["facts"]["counterparty.confirmed_fraud"] is True
    assert r3.json()["balance_after"] == 90000  # Seq 2 was NOT refunded!

    # Repeated or future/nonexistent ref_seq verdicts change nothing
    r4 = await client.post("/decide", json={
        "session_id": "S-ANA", "seq": 5, "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T22:08:00+06:00", "received_at": "2026-12-10T22:08:00+06:00",
        "ref_seq": 999, "verdict": "FRAUD",
    })
    assert r4.status_code == 200 and r4.json()["decision"] == "ACK"
