"""Tests for out-of-order buffering, gap_timeout_ms expiry, and 409 STALE_SEQ."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from tests.conftest import make_session_start, make_transfer


@pytest.mark.asyncio
async def test_out_of_order_reordering_ignores_received_at(client: httpx.AsyncClient) -> None:
    rules = [{
        "id": "R-OUT",
        "priority": 10,
        "enabled": True,
        "text": (
            "If the account has already sent 1 or more outgoing payments "
            "(transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, "
            "hold it for the analysts as mule activity, and don't check any further rules."
        ),
    }]
    await client.post("/decide", json=make_session_start("S-OOO", rules=rules, gap_timeout_ms=500))

    # Send seq=3 BEFORE seq=2 (even with seq=2 having a later received_at!)
    tr3 = make_transfer("S-OOO", seq=3, ts="2026-12-10T22:06:00+06:00", received_at="2026-12-10T22:06:01+06:00", amount=10000)
    tr2 = make_transfer("S-OOO", seq=2, ts="2026-12-10T22:05:00+06:00", received_at="2026-12-10T22:09:00+06:00", amount=10000)

    async def send_tr3():
        return await client.post("/decide", json=tr3)

    async def send_tr2():
        await asyncio.sleep(0.05)
        return await client.post("/decide", json=tr2)

    r3, r2 = await asyncio.gather(send_tr3(), send_tr2())
    assert r2.status_code == 200 and r2.json()["decision"] == "APPROVE"
    assert r2.json()["balance_after"] == 90000
    assert r2.json()["facts"]["f.out_count_10m"] == 0

    # seq=3 saw seq=2 in history -> HOLD!
    assert r3.status_code == 200 and r3.json()["decision"] == "HOLD"
    assert r3.json()["balance_after"] == 80000
    assert r3.json()["facts"]["f.out_count_10m"] == 1


@pytest.mark.asyncio
async def test_dropped_event_gap_timeout_and_stale_seq(client: httpx.AsyncClient) -> None:
    # Use a fast gap_timeout_ms (200ms) for rapid test execution
    await client.post("/decide", json=make_session_start("S-GAP", gap_timeout_ms=200))

    # Drop seq=2 and seq=3; send seq=4 directly -> waits ~200ms, skips 2 & 3, processes 4
    tr4 = make_transfer("S-GAP", seq=4, ts="2026-12-10T22:07:00+06:00", amount=5000)
    r4 = await client.post("/decide", json=tr4)
    assert r4.status_code == 200
    assert r4.json()["decision"] == "APPROVE"
    assert r4.json()["balance_after"] == 95000

    # Late copy of dropped seq=2 arrives -> 409 STALE_SEQ
    tr2_late = make_transfer("S-GAP", seq=2, ts="2026-12-10T22:05:00+06:00", amount=5000)
    r2 = await client.post("/decide", json=tr2_late)
    assert r2.status_code == 409
    assert r2.json() == {"error": "STALE_SEQ"}

    # Late copy of dropped seq=3 also -> 409 STALE_SEQ
    tr3_late = make_transfer("S-GAP", seq=3, ts="2026-12-10T22:06:00+06:00", amount=5000)
    r3 = await client.post("/decide", json=tr3_late)
    assert r3.status_code == 409
    assert r3.json() == {"error": "STALE_SEQ"}
