"""Shared pytest fixtures and event factory helpers."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.main import create_app


@pytest.fixture
async def client():
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
    await app.state.session_manager.shutdown()


def make_customer(
    cid: str = "C-1",
    *,
    segment: str = "SALARIED",
    age_band: str = "26-35",
    account_age_days: int = 365,
    last_active_days: int = 1,
    avg_monthly_out: int = 30000,
    home_geo: str = "Dhaka",
) -> dict[str, Any]:
    return {
        "id": cid,
        "segment": segment,
        "age_band": age_band,
        "account_age_days": account_age_days,
        "last_active_days": last_active_days,
        "avg_monthly_out": avg_monthly_out,
        "home_geo": home_geo,
    }


def make_session_start(
    session_id: str = "S-1",
    *,
    accounts: list[dict[str, Any]] | None = None,
    rules: list[dict[str, Any]] | None = None,
    default_decision: str = "APPROVE",
    default_reason: str = "NONE",
    hold_capacity_per_hour: int = 5,
    gap_timeout_ms: int = 1500,
    ts: str = "2026-12-10T22:00:00+06:00",
) -> dict[str, Any]:
    if accounts is None:
        accounts = [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}]
    return {
        "session_id": session_id,
        "seq": 1,
        "type": "SESSION_START",
        "ts": ts,
        "received_at": ts,
        "config": {
            "night_start": "2026-12-10T22:00:00+06:00",
            "night_end": "2026-12-11T04:00:00+06:00",
            "hold_capacity_per_hour": hold_capacity_per_hour,
            "gap_timeout_ms": gap_timeout_ms,
            "accounts": accounts,
            "rules": {
                "version": "R-1",
                "default": {"decision": default_decision, "reason": default_reason},
                "rules": rules or [],
            },
        },
    }


def make_transfer(
    session_id: str = "S-1",
    seq: int = 2,
    ts: str = "2026-12-10T22:05:00+06:00",
    *,
    customer: dict[str, Any] | None = None,
    account_id: str = "A-1",
    amount: int = 10000,
    rail: str = "NPSB",
    device_id: str = "D-1",
    geo: str = "Dhaka",
    cp_account_id: str = "X-1",
    cp_bank: str = "Other Bank",
    cp_name: str = "Vendor",
    cp_first_seen: str | None = None,
    memo: str | None = "payment",
    received_at: str | None = None,
) -> dict[str, Any]:
    ev: dict[str, Any] = {
        "session_id": session_id,
        "seq": seq,
        "type": "TRANSFER",
        "ts": ts,
        "received_at": received_at or ts,
        "customer": customer or make_customer(),
        "account_id": account_id,
        "amount": amount,
        "rail": rail,
        "device_id": device_id,
        "geo": geo,
        "counterparty": {
            "account_id": cp_account_id,
            "bank": cp_bank,
            "name": cp_name,
            "first_seen": cp_first_seen,
        },
    }
    if memo is not None:
        ev["memo"] = memo
    return ev
