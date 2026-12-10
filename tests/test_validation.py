"""Request validation tests covering every official 400 error code."""

from __future__ import annotations

import httpx
import pytest

from tests.conftest import make_session_start, make_transfer


@pytest.mark.asyncio
async def test_malformed_json_and_non_object(client: httpx.AsyncClient) -> None:
    r = await client.post("/decide", content=b"{bad json", headers={"Content-Type": "application/json"})
    assert r.status_code == 400
    assert r.json() == {"error": "MALFORMED_JSON"}

    r = await client.post("/decide", content=b"[1, 2, 3]", headers={"Content-Type": "application/json"})
    assert r.status_code == 400
    assert r.json() == {"error": "MALFORMED_JSON"}

    r = await client.post("/decide", content=b"", headers={"Content-Type": "application/json"})
    assert r.status_code == 400
    assert r.json() == {"error": "MALFORMED_JSON"}


@pytest.mark.asyncio
async def test_unknown_type_and_unknown_session(client: httpx.AsyncClient) -> None:
    r = await client.post("/decide", json={
        "session_id": "S-NOPE", "seq": 1, "type": "CRYPTO_WIRE",
        "ts": "2026-12-10T22:00:00+06:00", "received_at": "2026-12-10T22:00:00+06:00",
    })
    assert r.status_code == 400
    assert r.json() == {"error": "UNKNOWN_TYPE"}

    r = await client.post("/decide", json=make_transfer("S-MISSING", seq=2))
    assert r.status_code == 400
    assert r.json() == {"error": "UNKNOWN_SESSION"}


@pytest.mark.asyncio
async def test_missing_and_invalid_fields_do_not_consume_seq(client: httpx.AsyncClient) -> None:
    await client.post("/decide", json=make_session_start("S-VAL"))

    # Missing required field
    bad_missing = make_transfer("S-VAL", seq=2)
    del bad_missing["rail"]
    r = await client.post("/decide", json=bad_missing)
    assert r.status_code == 400 and r.json() == {"error": "MISSING_FIELD"}

    # Missing counterparty.first_seen KEY (even though null is valid!)
    bad_fs = make_transfer("S-VAL", seq=2)
    del bad_fs["counterparty"]["first_seen"]
    r = await client.post("/decide", json=bad_fs)
    assert r.status_code == 400 and r.json() == {"error": "MISSING_FIELD"}

    # Non-positive amount
    bad_amt = make_transfer("S-VAL", seq=2, amount=0)
    r = await client.post("/decide", json=bad_amt)
    assert r.status_code == 400 and r.json() == {"error": "INVALID_FIELD"}

    # Boolean disguised as int for amount
    bad_bool = make_transfer("S-VAL", seq=2)
    bad_bool["amount"] = True
    r = await client.post("/decide", json=bad_bool)
    assert r.status_code == 400 and r.json() == {"error": "INVALID_FIELD"}

    # Unknown rail
    bad_rail = make_transfer("S-VAL", seq=2, rail="SWIFT")
    r = await client.post("/decide", json=bad_rail)
    assert r.status_code == 400 and r.json() == {"error": "INVALID_FIELD"}

    # Malformed timestamp
    bad_ts = make_transfer("S-VAL", seq=2, ts="2026-12-10 22:05:00")
    r = await client.post("/decide", json=bad_ts)
    assert r.status_code == 400 and r.json() == {"error": "INVALID_FIELD"}

    # Unknown source account
    bad_acc = make_transfer("S-VAL", seq=2, account_id="A-999")
    r = await client.post("/decide", json=bad_acc)
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_ACCOUNT"}

    # Unknown INTERNAL transfer counterparty account
    bad_int = make_transfer("S-VAL", seq=2, rail="INTERNAL", cp_account_id="A-999")
    r = await client.post("/decide", json=bad_int)
    assert r.status_code == 400 and r.json() == {"error": "UNKNOWN_ACCOUNT"}

    # Now send VALID seq=2 — proves none of the 400s consumed seq=2 or mutated state!
    valid = make_transfer("S-VAL", seq=2, amount=5000)
    r = await client.post("/decide", json=valid)
    assert r.status_code == 200
    assert r.json()["decision"] == "APPROVE"
    assert r.json()["balance_after"] == 95000
