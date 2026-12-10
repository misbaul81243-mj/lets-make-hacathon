"""Ledger operations: balances, holds, hold capacity per Dhaka hour, freezes (Problem Statement §10)."""

from __future__ import annotations

from datetime import datetime

from app.models import HoldRecord, SessionState


def dhaka_hour_key(event_ts: datetime) -> tuple[int, int, int, int]:
    """Return the Dhaka clock hour bucket (year, month, day, hour)."""
    return (event_ts.year, event_ts.month, event_ts.day, event_ts.hour)


def credit_account(session: SessionState, account_id: str, amount: int) -> int:
    """Credit amount to account (allowed even if frozen) and return new balance."""
    acc = session.accounts[account_id]
    acc.balance += amount
    return acc.balance


def debit_account(session: SessionState, account_id: str, amount: int) -> int:
    """Debit amount from account and return new available balance."""
    acc = session.accounts[account_id]
    acc.balance -= amount
    return acc.balance


def freeze_account(session: SessionState, account_id: str) -> None:
    """Permanently freeze an account for the rest of the night."""
    session.accounts[account_id].frozen = True


def is_account_frozen(session: SessionState, account_id: str) -> bool:
    return session.accounts[account_id].frozen


def get_available_balance(session: SessionState, account_id: str) -> int:
    return session.accounts[account_id].balance


def has_hold_capacity(session: SessionState, event_ts: datetime) -> bool:
    """Check whether analyst hold capacity remains for the event's Dhaka clock hour."""
    key = dhaka_hour_key(event_ts)
    used = session.holds_per_hour.get(key, 0)
    return used < session.hold_capacity_per_hour


def consume_hold_capacity(session: SessionState, event_ts: datetime) -> None:
    """Consume 1 unit of hold capacity for this Dhaka hour (never refunded)."""
    key = dhaka_hour_key(event_ts)
    session.holds_per_hour[key] = session.holds_per_hour.get(key, 0) + 1


def create_hold(
    session: SessionState,
    seq: int,
    account_id: str,
    amount: int,
    *,
    is_internal: bool,
    counterparty_account_id: str | None,
) -> int:
    """Reserve funds for a HOLD and record the open hold. Returns new available balance."""
    new_balance = debit_account(session, account_id, amount)
    session.holds[seq] = HoldRecord(
        seq=seq,
        account_id=account_id,
        amount=amount,
        is_internal=is_internal,
        counterparty_account_id=counterparty_account_id,
        status="OPEN",
    )
    return new_balance


def release_hold(session: SessionState, ref_seq: int) -> bool:
    """Release an open hold (FRAUD verdict), returning reserved funds to sender."""
    hold = session.holds.get(ref_seq)
    if hold is None or hold.status != "OPEN":
        return False
    hold.status = "RELEASED"
    credit_account(session, hold.account_id, hold.amount)
    return True


def capture_hold(session: SessionState, ref_seq: int) -> bool:
    """Capture an open hold (LEGIT verdict), crediting receiver if INTERNAL transfer."""
    hold = session.holds.get(ref_seq)
    if hold is None or hold.status != "OPEN":
        return False
    hold.status = "CAPTURED"
    if hold.is_internal and hold.counterparty_account_id is not None:
        credit_account(session, hold.counterparty_account_id, hold.amount)
    return True
