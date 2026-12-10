"""Tests for idempotency and 409 PAYLOAD_MISMATCH (Problem Statement §6 & §8.4)."""

from __future__ import annotations

import httpx
import pytest

from tests.conftest import make_session_start, make_transfer


@pytest.mark.asyncio
async def test_duplicate_returns_exact_original_response_after_rules_update(client: httpx.AsyncClient) -> None:
    await client.post("/decide", json=make_session_start("S-IDEM"))

    tr = make_transfer("S-IDEM", seq=2, amount=10000)
    r1 = await client.post("/decide", json=tr)
    assert r1.status_code == 200
    orig = r1.json()
    assert orig["decision"] == "APPROVE"
    assert orig["balance_after"] == 90000

    # Change rules to decline everything!
    await client.post("/decide", json={
        "session_id": "S-IDEM", "seq": 3, "type": "RULES_UPDATE",
        "ts": "2026-12-10T22:06:00+06:00", "received_at": "2026-12-10T22:06:00+06:00",
        "rules": {
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{
                "id": "R-ALL", "priority": 1, "enabled": True,
                "text": "If the amount is 1 Taka or more, decline it as account takeover, and don't check any further rules.",
            }],
        },
    })

    # Duplicate of seq=2 MUST still return the exact original APPROVE response without double debit!
    r_dup = await client.post("/decide", json=tr)
    assert r_dup.status_code == 200
    assert r_dup.json() == orig

    # Same seq=2 with a different payload MUST return 409 PAYLOAD_MISMATCH!
    modified = dict(tr)
    modified["amount"] = 10001
    r_mis = await client.post("/decide", json=modified)
    assert r_mis.status_code == 409
    assert r_mis.json() == {"error": "PAYLOAD_MISMATCH"}

    # Balance was only debited once (90000), verified by seq=4 reading account.balance or declining
    r_next = await client.post("/decide", json=make_transfer("S-IDEM", seq=4, ts="2026-12-10T22:07:00+06:00", amount=5000))
    assert r_next.json()["balance_after"] == 90000
