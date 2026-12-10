"""7-step banking decision pipeline for money events (Problem Statement §10.2)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from app.config import MONEY_IN_TYPES
from app.ledger import (
    consume_hold_capacity,
    create_hold,
    credit_account,
    debit_account,
    freeze_account,
    get_available_balance,
    has_hold_capacity,
    is_account_frozen,
)
from app.models import SessionState
from app.rule_engine import evaluate_ruleset


def _format_fact_value(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, str):
        return json.dumps(val, ensure_ascii=False)
    return str(val)


def _build_explanation(
    decision: str,
    reason_codes: list[str],
    matched_rules: list[str],
    facts: dict[str, Any] | None = None,
    actions: list[dict[str, Any]] | None = None,
) -> str:
    reasons_str = ", ".join(reason_codes)
    if matched_rules:
        rules_str = ", ".join(matched_rules)
        base = f"{decision} by {rules_str} ({reasons_str})"
    else:
        base = f"{decision} ({reasons_str})"

    if actions:
        action_str = ", ".join(f"{a['type']} {a['account_id']}" for a in actions)
        base += f" with actions: {action_str}"

    if facts:
        facts_str = ", ".join(f"{k}={_format_fact_value(v)}" for k, v in facts.items())
        return f"{base}; facts: {facts_str}."
    return f"{base}."


def process_money_event(
    session: SessionState,
    event: dict[str, Any],
    event_ts: datetime,
) -> dict[str, Any]:
    """Execute the exact 7-step decision pipeline (Problem Statement §10.2)."""
    ev_type: str = event["type"]
    account_id: str = event["account_id"]
    amount: int = event["amount"]
    seq: int = event["seq"]

    # Step 1: Money coming in (SALARY_CREDIT, REMITTANCE_IN)
    if ev_type in MONEY_IN_TYPES:
        balance_after = credit_account(session, account_id, amount)
        return {
            "decision": "APPROVE",
            "reason_codes": ["NONE"],
            "matched_rules": [],
            "actions": [],
            "balance_after": balance_after,
            "explanation": f"APPROVE incoming {ev_type} of {amount} Taka; balance is now {balance_after}.",
        }

    # Step 2: Frozen account
    if is_account_frozen(session, account_id):
        balance_after = get_available_balance(session, account_id)
        return {
            "decision": "DECLINE",
            "reason_codes": ["ACCOUNT_FROZEN"],
            "matched_rules": [],
            "actions": [],
            "balance_after": balance_after,
            "explanation": f"DECLINE because account {account_id} is frozen (ACCOUNT_FROZEN).",
        }

    # Step 3: Funds check
    available = get_available_balance(session, account_id)
    if available < amount:
        return {
            "decision": "DECLINE",
            "reason_codes": ["INSUFFICIENT_FUNDS"],
            "matched_rules": [],
            "actions": [],
            "balance_after": available,
            "explanation": (
                f"DECLINE due to insufficient funds: available {available} < amount {amount} "
                "(INSUFFICIENT_FUNDS)."
            ),
        }

    # Step 4: Rule engine
    eval_result = evaluate_ruleset(session.ruleset, event, event_ts, session)
    decision = eval_result.decision
    reason_codes = list(eval_result.reason_codes)
    matched_rules = list(eval_result.matched_rules)
    facts = eval_result.facts

    # Step 5: Hold capacity
    if decision == "HOLD":
        if not has_hold_capacity(session, event_ts):
            decision = "APPROVE"
            reason_codes = ["HOLD_CAPACITY_EXCEEDED"]
            # matched_rules does NOT change (Problem Statement §10.2 step 5)
        else:
            consume_hold_capacity(session, event_ts)

    # Step 6: Freeze
    actions: list[dict[str, Any]] = []
    if decision == "DECLINE" and eval_result.should_freeze:
        freeze_account(session, account_id)
        actions = [{"type": "FREEZE", "account_id": account_id}]

    # Step 7: Apply money effect and compute balance_after
    is_internal = ev_type == "TRANSFER" and event.get("rail") == "INTERNAL"
    cp_account_id = event["counterparty"]["account_id"] if is_internal else None

    if decision == "APPROVE":
        balance_after = debit_account(session, account_id, amount)
        if is_internal and cp_account_id is not None:
            credit_account(session, cp_account_id, amount)
    elif decision == "HOLD":
        balance_after = create_hold(
            session,
            seq,
            account_id,
            amount,
            is_internal=is_internal,
            counterparty_account_id=cp_account_id,
        )
    else:  # DECLINE
        balance_after = get_available_balance(session, account_id)

    explanation = _build_explanation(decision, reason_codes, matched_rules, facts, actions)

    return {
        "decision": decision,
        "reason_codes": reason_codes,
        "matched_rules": matched_rules,
        "actions": actions,
        "balance_after": balance_after,
        "facts": facts,
        "explanation": explanation,
    }
