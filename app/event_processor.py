"""Event dispatch and state transitions for all 15 official event types."""

from __future__ import annotations

from typing import Any

from app.analyst import process_analyst_verdict
from app.banking import process_money_event
from app.config import MONEY_TYPES, make_ack_response
from app.models import CompilationError, HistoryEvent, SessionState
from app.rule_compiler import compile_ruleset
from app.utils import parse_timestamp


def execute_session_event(
    session: SessionState,
    event: dict[str, Any],
) -> tuple[int, dict[str, Any]]:
    """
    Execute a validated, in-order event against `session` (must be called under `session.lock`).
    Returns (http_status_code, response_body_dict).
    """
    ev_type: str = event["type"]
    seq: int = event["seq"]
    event_ts = parse_timestamp(event["ts"])
    assert event_ts is not None

    if ev_type == "RULES_UPDATE":
        try:
            compiled = compile_ruleset(event["rules"])
            session.ruleset = compiled
            status_code = 200
            body = make_ack_response()
        except CompilationError:
            # Rule Language §1.8: previous ruleset stays in force; event still takes its seq turn
            status_code = 422
            body = {"error": "COMPILATION_FAILED"}
        session.history.append(HistoryEvent(seq=seq, event_type=ev_type, ts=event_ts, event=event))
        return status_code, body

    if ev_type == "ANALYST_VERDICT":
        process_analyst_verdict(session, event)
        session.history.append(HistoryEvent(seq=seq, event_type=ev_type, ts=event_ts, event=event))
        return 200, make_ack_response()

    if ev_type == "SESSION_END":
        session.ended = True
        session.history.append(HistoryEvent(seq=seq, event_type=ev_type, ts=event_ts, event=event))
        return 200, make_ack_response()

    if ev_type in MONEY_TYPES:
        body = process_money_event(session, event, event_ts)
        # Append to history AFTER evaluation so earlier-only features don't see current event,
        # while include_current features explicitly check the current event.
        session.history.append(HistoryEvent(seq=seq, event_type=ev_type, ts=event_ts, event=event))
        return 200, body

    # Non-money operational events: LOGIN, DEVICE_CHANGE, SIM_SWAP, PASSWORD_RESET, BENEFICIARY_ADD
    session.history.append(HistoryEvent(seq=seq, event_type=ev_type, ts=event_ts, event=event))
    return 200, make_ack_response()
