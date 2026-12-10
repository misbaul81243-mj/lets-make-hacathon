"""Concurrency tests: 30 simultaneous rush-hour withdrawals from the same account."""

from __future__ import annotations

import asyncio
import random

import httpx
import pytest

from tests.conftest import make_session_start, make_transfer


@pytest.mark.asyncio
async def test_rush_hour_30_concurrent_withdrawals(client: httpx.AsyncClient) -> None:
    # Account starts with 100000; 30 concurrent withdrawals of 10000 each ->
    # exactly 10 APPROVED (seqs 2..11), 20 DECLINED with INSUFFICIENT_FUNDS (seqs 12..31)!
    await client.post("/decide", json=make_session_start("S-RUSH", gap_timeout_ms=1500))

    events = [
        make_transfer(
            "S-RUSH",
            seq=seq,
            ts=f"2026-12-10T22:05:{seq:02d}+06:00",
            amount=10000,
        )
        for seq in range(2, 32)
    ]
    # Shuffle delivery order to test simultaneous out-of-order rush hour!
    shuffled = list(events)
    random.Random(42).shuffle(shuffled)

    responses = await asyncio.gather(*(client.post("/decide", json=ev) for ev in shuffled))
    by_seq = {ev["seq"]: resp.json() for ev, resp in zip(shuffled, responses)}

    for resp in responses:
        assert resp.status_code == 200

    for seq in range(2, 12):
        assert by_seq[seq]["decision"] == "APPROVE"
        assert by_seq[seq]["balance_after"] == 100000 - (seq - 1) * 10000

    for seq in range(12, 32):
        assert by_seq[seq]["decision"] == "DECLINE"
        assert by_seq[seq]["reason_codes"] == ["INSUFFICIENT_FUNDS"]
        assert by_seq[seq]["balance_after"] == 0
