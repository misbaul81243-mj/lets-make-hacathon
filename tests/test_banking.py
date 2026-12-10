"""Tests for the 7-step banking decision pipeline (Problem Statement §10.2–10.5)."""

from __future__ import annotations

import httpx
import pytest

from tests.conftest import make_customer, make_session_start, make_transfer


@pytest.mark.asyncio
async def test_frozen_account_insufficient_funds_and_money_in_into_frozen(client: httpx.AsyncClient) -> None:
    rules = [{
        "id": "R-FREEZE",
        "priority": 10,
        "enabled": True,
        "text": "If the amount is 50000 Taka or more, decline it as an account takeover, freeze the account, and don't check any further rules.",
    }]
    await client.post("/decide", json=make_session_start("S-BANK", rules=rules))

    # Insufficient funds (step 3, before rules!)
    r_ins = await client.post("/decide", json=make_transfer("S-BANK", seq=2, amount=200000))
    assert r_ins.status_code == 200
    body = r_ins.json()
    assert body["decision"] == "DECLINE"
    assert body["reason_codes"] == ["INSUFFICIENT_FUNDS"]
    assert body["matched_rules"] == []
    assert body["actions"] == []
    assert body["balance_after"] == 100000
    assert "facts" not in body

    # Trigger DECLINE + FREEZE (step 6)
    r_frz = await client.post("/decide", json=make_transfer("S-BANK", seq=3, ts="2026-12-10T22:06:00+06:00", amount=60000))
    body_frz = r_frz.json()
    assert body_frz["decision"] == "DECLINE"
    assert body_frz["matched_rules"] == ["R-FREEZE"]
    assert body_frz["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
    assert body_frz["balance_after"] == 100000  # DECLINE changes nothing

    # Later money-out is declined at step 2 with ACCOUNT_FROZEN
    r_after = await client.post("/decide", json=make_transfer("S-BANK", seq=4, ts="2026-12-10T22:07:00+06:00", amount=100))
    body_after = r_after.json()
    assert body_after["decision"] == "DECLINE"
    assert body_after["reason_codes"] == ["ACCOUNT_FROZEN"]
    assert body_after["matched_rules"] == []
    assert body_after["actions"] == []
    assert body_after["balance_after"] == 100000
    assert "facts" not in body_after

    # Money coming in (SALARY_CREDIT) is STILL credited even into a frozen account!
    r_sal = await client.post("/decide", json={
        "session_id": "S-BANK", "seq": 5, "type": "SALARY_CREDIT",
        "ts": "2026-12-10T22:08:00+06:00", "received_at": "2026-12-10T22:08:00+06:00",
        "customer": make_customer("C-1"), "account_id": "A-1", "amount": 25000, "source": "Corp",
    })
    assert r_sal.status_code == 200
    assert r_sal.json()["decision"] == "APPROVE"
    assert r_sal.json()["reason_codes"] == ["NONE"]
    assert r_sal.json()["balance_after"] == 125000


@pytest.mark.asyncio
async def test_hold_capacity_per_dhaka_hour_and_never_refunded(client: httpx.AsyncClient) -> None:
    rules = [{
        "id": "R-HOLD",
        "priority": 10,
        "enabled": True,
        "text": "If the amount is 1000 Taka or more, hold it for the analysts as mule activity, and don't check any further rules.",
    }]
    await client.post("/decide", json=make_session_start("S-CAP", hold_capacity_per_hour=1, rules=rules))

    # 1st HOLD in hour 22 -> uses capacity (1/1)
    r1 = await client.post("/decide", json=make_transfer("S-CAP", seq=2, ts="2026-12-10T22:10:00+06:00", amount=5000))
    assert r1.json()["decision"] == "HOLD"
    assert r1.json()["reason_codes"] == ["MULE_ACTIVITY"]
    assert r1.json()["matched_rules"] == ["R-HOLD"]
    assert r1.json()["balance_after"] == 95000

    # Resolve the hold with FRAUD -> balance refunded, BUT hour 22 capacity is NEVER refunded!
    await client.post("/decide", json={
        "session_id": "S-CAP", "seq": 3, "type": "ANALYST_VERDICT",
        "ts": "2026-12-10T22:15:00+06:00", "received_at": "2026-12-10T22:15:00+06:00",
        "ref_seq": 2, "verdict": "FRAUD",
    })

    # 2nd HOLD in hour 22 -> HOLD_CAPACITY_EXCEEDED -> becomes APPROVE, matched_rules UNCHANGED!
    r2 = await client.post("/decide", json=make_transfer("S-CAP", seq=4, ts="2026-12-10T22:20:00+06:00", amount=5000))
    b2 = r2.json()
    assert b2["decision"] == "APPROVE"
    assert b2["reason_codes"] == ["HOLD_CAPACITY_EXCEEDED"]
    assert b2["matched_rules"] == ["R-HOLD"]
    assert b2["balance_after"] == 95000  # 100000 (after refund) - 5000

    # Next Dhaka hour (23:05) has fresh capacity -> HOLD works again!
    r3 = await client.post("/decide", json=make_transfer("S-CAP", seq=5, ts="2026-12-10T23:05:00+06:00", amount=5000))
    assert r3.json()["decision"] == "HOLD"
    assert r3.json()["balance_after"] == 90000
