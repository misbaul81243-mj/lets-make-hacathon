"""Sequence-based event ordering, out-of-order buffering, gap timeout, and idempotency."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from app.event_processor import execute_session_event
from app.models import APIError, PendingEntry, ProcessedRecord, SessionState


def _cancel_gap_timer(session: SessionState) -> None:
    if session.gap_timer_handle is not None:
        session.gap_timer_handle.cancel()
        session.gap_timer_handle = None
        session.gap_timer_target_seq = None


def _drain_ready(session: SessionState) -> None:
    """
    Process all contiguous buffered events starting at session.next_expected_seq.
    Must be called while holding session.lock.
    """
    while session.next_expected_seq in session.pending:
        seq = session.next_expected_seq
        entry = session.pending.pop(seq)
        try:
            status_code, response_body = execute_session_event(session, entry.event)
        except Exception as exc:
            if not entry.future.done():
                entry.future.set_exception(exc)
            session.next_expected_seq = seq + 1
            continue

        session.processed[seq] = ProcessedRecord(
            seq=seq,
            canonical_payload=entry.canonical_payload,
            status_code=status_code,
            response_body=response_body,
            event=entry.event,
        )
        session.next_expected_seq = seq + 1

        if not entry.future.done():
            entry.future.set_result((status_code, response_body))


def _schedule_gap_timer(session: SessionState) -> None:
    """Schedule a gap timeout timer for the current missing next_expected_seq."""
    if not session.pending:
        _cancel_gap_timer(session)
        return

    target_seq = session.next_expected_seq
    if session.gap_timer_handle is not None and session.gap_timer_target_seq == target_seq:
        return

    _cancel_gap_timer(session)
    loop = asyncio.get_running_loop()
    delay_sec = max(0.0, session.gap_timeout_ms / 1000.0)

    def _fire() -> None:
        asyncio.create_task(_on_gap_timeout(session, target_seq))

    session.gap_timer_target_seq = target_seq
    session.gap_timer_handle = loop.call_later(delay_sec, _fire)


async def _on_gap_timeout(session: SessionState, expected_seq: int) -> None:
    """Handle expiry of gap_timeout_ms: skip missing sequence(s) and drain pending events."""
    async with session.lock:
        if session.next_expected_seq != expected_seq or not session.pending:
            return

        session.gap_timer_handle = None
        session.gap_timer_target_seq = None

        min_pending = min(session.pending.keys())
        for missing_seq in range(session.next_expected_seq, min_pending):
            session.skipped_seqs.add(missing_seq)
        session.next_expected_seq = min_pending

        _drain_ready(session)

        if session.pending:
            _schedule_gap_timer(session)


async def submit_ordered_event(
    session: SessionState,
    event: dict[str, Any],
    canonical_payload: str,
) -> tuple[int, dict[str, Any]]:
    """
    Submit a validated event into a session's sequence-ordered processor.
    Handles:
      - Exact idempotency (duplicate seq + identical payload -> original response)
      - Conflicting duplicate (duplicate seq + different payload -> 409 PAYLOAD_MISMATCH)
      - Stale sequence (seq already skipped after gap timeout -> 409 STALE_SEQ)
      - In-order immediate execution & draining
      - Out-of-order buffering with configurable gap_timeout_ms
      - Concurrent identical duplicate coalescing while buffered
    """
    seq: int = event["seq"]
    future: asyncio.Future[tuple[int, dict[str, Any]]]

    async with session.lock:
        # 1. Already processed: idempotency or PAYLOAD_MISMATCH
        existing = session.processed.get(seq)
        if existing is not None:
            if existing.canonical_payload == canonical_payload:
                return existing.status_code, existing.response_body
            raise APIError(409, "PAYLOAD_MISMATCH", f"Conflicting payload for already-processed seq {seq}")

        # 2. Already skipped / stale sequence
        if seq in session.skipped_seqs or seq < session.next_expected_seq:
            raise APIError(409, "STALE_SEQ", f"Sequence {seq} is stale; night is at seq {session.next_expected_seq}")

        # 3. Currently buffered in pending queue (duplicate in-flight delivery)
        pending_entry = session.pending.get(seq)
        if pending_entry is not None:
            if pending_entry.canonical_payload == canonical_payload:
                future = pending_entry.future
            else:
                raise APIError(409, "PAYLOAD_MISMATCH", f"Conflicting payload for buffered seq {seq}")
        else:
            # 4. New event >= next_expected_seq
            loop = asyncio.get_running_loop()
            future = loop.create_future()
            session.pending[seq] = PendingEntry(
                seq=seq,
                event=event,
                canonical_payload=canonical_payload,
                future=future,
                arrived_monotonic=time.monotonic(),
            )

            if seq == session.next_expected_seq:
                _cancel_gap_timer(session)
                _drain_ready(session)
                if session.pending:
                    _schedule_gap_timer(session)
            else:
                _schedule_gap_timer(session)

    # Wait outside the session lock so other events (including the missing seq!) can arrive
    return await future
