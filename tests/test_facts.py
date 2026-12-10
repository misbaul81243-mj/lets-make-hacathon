"""Tests for all 8 built-in facts and graded facts response filtering."""

from __future__ import annotations

import httpx
import pytest

from tests.conftest import make_customer, make_session_start, make_transfer


@pytest.mark.asyncio
async def test_all_builtin_facts_and_filtering(client: httpx.AsyncClient) -> None:
    rules = [
        {
            "id": "R-FACTS",
            "priority": 10,
            "enabled": True,
            "text": (
                "If all of these: the available balance is 1000 Taka or more, "
                "the transaction hour is 22 or more, "
                "the transaction is away from the customer's home city, "
                "the amount as a percentage of the customer's monthly average is 100 or more, "
                "the payee is new, "
                "how many days ago the customer first paid this payee is 10 or more, "
                "the payee is a confirmed fraudster, "
                "full minutes since this customer last added this payee as a beneficiary is 30 or less, "
                "and the amount is 5000 Taka or more, "
                "then hold it for the analysts as an account takeover, and keep checking the rest."
            ),
        },
        {
            "id": "R-DISABLED",
            "priority": 20,
            "enabled": False,
            "text": (
                "If the customer's SIM was swapped 60 minutes ago or less, "
                "decline it as account takeover, and don't check any further rules."
            ),
        },
    ]
    await client.post("/decide", json=make_session_start("S-F", rules=rules))

    # Add beneficiary at 22:00:00
    await client.post("/decide", json={
        "session_id": "S-F", "seq": 2, "type": "BENEFICIARY_ADD",
        "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
        "customer": make_customer("C-1", avg_monthly_out=0, home_geo="Rajshahi"),
        "beneficiary": {"account_id": "X-55", "bank": "EBL", "name": "Payee"},
    })

    # Transfer at 22:15:45 (15 full mins after beneficiary add) with first_seen 5 days ago
    tr = make_transfer(
        "S-F", 3, "2026-12-10T22:15:45+06:00",
        customer=make_customer("C-1", avg_monthly_out=0, home_geo="Rajshahi"),
        amount=5000, geo="Dhaka", cp_account_id="X-55", cp_first_seen="2026-12-05",
    )
    resp = await client.post("/decide", json=tr)
    assert resp.status_code == 200
    facts = resp.json()["facts"]

    assert facts["account.balance"] == 100000
    assert facts["txn.hour"] == 22
    assert facts["txn.geo_is_home"] is False
    # avg_monthly_out = 0 -> max(1, 0) = 1 -> 5000 * 100 // 1 = 500000
    assert facts["txn.amount_pct_of_monthly_avg"] == 500000
    assert facts["counterparty.is_new"] is False
    assert facts["counterparty.first_seen_days"] == 5
    assert facts["counterparty.confirmed_fraud"] is False
    assert facts["counterparty.mins_since_beneficiary_add"] == 15

    # Must NOT include event.amount or disabled rule's f.mins_since_sim_swap!
    assert "event.amount" not in facts
    assert "f.mins_since_sim_swap" not in facts

    # On BILL_PAY (no geo, no counterparty), txn.geo_is_home and counterparty.* must be null
    bill = {
        "session_id": "S-F", "seq": 4, "type": "BILL_PAY",
        "ts": "2026-12-10T22:20:00+06:00", "received_at": "2026-12-10T22:20:00+06:00",
        "customer": make_customer("C-1", avg_monthly_out=20000, home_geo="Rajshahi"),
        "account_id": "A-1", "amount": 3000, "biller_category": "GAS",
    }
    resp2 = await client.post("/decide", json=bill)
    f2 = resp2.json()["facts"]
    assert f2["account.balance"] == 95000
    assert f2["txn.geo_is_home"] is None
    assert f2["txn.amount_pct_of_monthly_avg"] == 15
    assert f2["counterparty.is_new"] is None
    assert f2["counterparty.first_seen_days"] is None
    assert f2["counterparty.confirmed_fraud"] is None
    assert f2["counterparty.mins_since_beneficiary_add"] is None
