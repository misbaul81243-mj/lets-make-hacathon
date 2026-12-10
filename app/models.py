"""Internal data models for sessions, ledger, rules, and event ordering."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


class APIError(Exception):
    """Structured API error with HTTP status and exact official error code."""

    def __init__(self, status_code: int, error_code: str, detail: str = "") -> None:
        super().__init__(detail or error_code)
        self.status_code = status_code
        self.error_code = error_code
        self.detail = detail


class CompilationError(Exception):
    """Raised when an English rule or ruleset cannot be compiled safely."""


@dataclass
class RuleOutcome:
    decision: str  # APPROVE | HOLD | DECLINE
    reason: str    # Fraud family or NONE
    freeze: bool = False


@dataclass
class CompiledRule:
    id: str
    priority: int
    enabled: bool
    when: dict[str, Any]
    then: RuleOutcome
    stop: bool
    referenced_facts: list[str] = field(default_factory=list)


@dataclass
class CompiledRuleset:
    version: str
    default_decision: str
    default_reason: str
    rules: list[CompiledRule] = field(default_factory=list)

    def enabled_rules_sorted(self) -> list[CompiledRule]:
        """Return enabled rules ordered by ascending (priority, id)."""
        return sorted(
            (r for r in self.rules if r.enabled),
            key=lambda r: (r.priority, r.id),
        )


@dataclass
class AccountState:
    account_id: str
    customer_id: str
    balance: int  # Available balance in whole Taka
    frozen: bool = False


@dataclass
class HoldRecord:
    seq: int
    account_id: str
    amount: int
    is_internal: bool
    counterparty_account_id: str | None
    status: str = "OPEN"  # OPEN | RELEASED | CAPTURED


@dataclass
class HistoryEvent:
    seq: int
    event_type: str
    ts: datetime
    event: dict[str, Any]


@dataclass
class ProcessedRecord:
    seq: int
    canonical_payload: str
    status_code: int
    response_body: dict[str, Any]
    event: dict[str, Any]


@dataclass
class PendingEntry:
    seq: int
    event: dict[str, Any]
    canonical_payload: str
    future: asyncio.Future[tuple[int, dict[str, Any]]]
    arrived_monotonic: float


@dataclass
class SessionState:
    session_id: str
    night_start: datetime
    night_end: datetime
    hold_capacity_per_hour: int
    gap_timeout_ms: int
    accounts: dict[str, AccountState]
    ruleset: CompiledRuleset

    # Ordering & idempotency
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    next_expected_seq: int = 1
    processed: dict[int, ProcessedRecord] = field(default_factory=dict)
    skipped_seqs: set[int] = field(default_factory=set)
    pending: dict[int, PendingEntry] = field(default_factory=dict)
    gap_timer_handle: asyncio.TimerHandle | None = None
    gap_timer_target_seq: int | None = None

    # Ledger, holds, fraud state, history
    holds: dict[int, HoldRecord] = field(default_factory=dict)
    holds_per_hour: dict[tuple[int, int, int, int], int] = field(default_factory=dict)
    confirmed_fraud_payees: set[str] = field(default_factory=set)
    history: list[HistoryEvent] = field(default_factory=list)
    ended: bool = False
