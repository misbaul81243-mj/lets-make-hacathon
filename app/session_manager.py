"""Session lifecycle management with strict isolation between nights."""

from __future__ import annotations

import asyncio
from typing import Any

from app.config import make_ack_response
from app.models import (
    AccountState,
    APIError,
    CompilationError,
    HistoryEvent,
    ProcessedRecord,
    SessionState,
)
from app.rule_compiler import compile_ruleset, make_empty_fallback_ruleset
from app.utils import parse_timestamp


class SessionManager:
    """Manages independent in-memory SessionState instances keyed by session_id."""

    def __init__(self) -> None:
        self._sessions: dict[str, SessionState] = {}
        self._registry_lock = asyncio.Lock()

    def get_session(self, session_id: str) -> SessionState | None:
        return self._sessions.get(session_id)

    async def handle_session_start(
        self,
        event: dict[str, Any],
        canonical_payload: str,
    ) -> tuple[int, dict[str, Any]]:
        """
        Initialize a new session from SESSION_START, or apply idempotency / PAYLOAD_MISMATCH
        if SESSION_START for this session_id already arrived.
        """
        session_id: str = event["session_id"]
        seq: int = event["seq"]

        async with self._registry_lock:
            existing = self._sessions.get(session_id)
            if existing is not None:
                # Duplicate or conflicting SESSION_START
                rec = existing.processed.get(seq)
                if rec is not None:
                    if rec.canonical_payload == canonical_payload:
                        return rec.status_code, rec.response_body
                    raise APIError(409, "PAYLOAD_MISMATCH", f"Conflicting SESSION_START for {session_id}")
                raise APIError(409, "PAYLOAD_MISMATCH", f"Session {session_id} already started")

            cfg = event["config"]
            night_start = parse_timestamp(cfg["night_start"])
            night_end = parse_timestamp(cfg["night_end"])
            event_ts = parse_timestamp(event["ts"])
            assert night_start is not None and night_end is not None and event_ts is not None

            accounts: dict[str, AccountState] = {}
            for acc in cfg["accounts"]:
                acc_id = acc["account_id"]
                accounts[acc_id] = AccountState(
                    account_id=acc_id,
                    customer_id=acc["customer_id"],
                    balance=acc["balance"],
                    frozen=False,
                )

            raw_ruleset = cfg["rules"]
            try:
                compiled_ruleset = compile_ruleset(raw_ruleset)
                status_code = 200
                response_body: dict[str, Any] = make_ack_response()
            except CompilationError:
                # Rule Language §1.8:
                # After a failed SESSION_START the night exists with its config and accounts
                # but no rules: every event that reaches the rule engine gets the ruleset's default.
                compiled_ruleset = make_empty_fallback_ruleset(raw_ruleset)
                status_code = 422
                response_body = {"error": "COMPILATION_FAILED"}

            session = SessionState(
                session_id=session_id,
                night_start=night_start,
                night_end=night_end,
                hold_capacity_per_hour=cfg["hold_capacity_per_hour"],
                gap_timeout_ms=cfg["gap_timeout_ms"],
                accounts=accounts,
                ruleset=compiled_ruleset,
                next_expected_seq=seq + 1,
            )
            session.processed[seq] = ProcessedRecord(
                seq=seq,
                canonical_payload=canonical_payload,
                status_code=status_code,
                response_body=response_body,
                event=event,
            )
            session.history.append(
                HistoryEvent(seq=seq, event_type="SESSION_START", ts=event_ts, event=event)
            )
            self._sessions[session_id] = session
            return status_code, response_body

    async def shutdown(self) -> None:
        """Cancel any pending gap timers cleanly on application shutdown."""
        async with self._registry_lock:
            for session in self._sessions.values():
                if session.gap_timer_handle is not None:
                    session.gap_timer_handle.cancel()
                    session.gap_timer_handle = None
            self._sessions.clear()
