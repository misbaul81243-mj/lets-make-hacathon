"""Analyst verdict processing (Problem Statement §10.4)."""

from __future__ import annotations

from typing import Any

from app.ledger import capture_hold, release_hold
from app.models import SessionState


def process_analyst_verdict(session: SessionState, event: dict[str, Any]) -> None:
    """
    Apply an ANALYST_VERDICT event:
    - If ref_seq had a stored decision of HOLD and hold is still open:
        * FRAUD -> release hold (return reserved funds to sender)
        * LEGIT -> capture hold (and credit receiver if INTERNAL transfer)
    - If verdict is FRAUD and ref_seq was a processed TRANSFER (regardless of decision):
        * Mark counterparty.account_id as confirmed fraudster for rest of night.
    - In all other cases, no money effect.
    """
    ref_seq: int = event["ref_seq"]
    verdict: str = event["verdict"]

    ref_record = session.processed.get(ref_seq)
    if ref_record is None:
        return

    # 1. Hold resolution (only if stored decision was HOLD and hold is still open)
    if ref_record.response_body.get("decision") == "HOLD":
        if verdict == "FRAUD":
            release_hold(session, ref_seq)
        elif verdict == "LEGIT":
            capture_hold(session, ref_seq)

    # 2. Confirmed fraudulent counterparty (on FRAUD verdict for ANY processed TRANSFER)
    if verdict == "FRAUD" and ref_record.event.get("type") == "TRANSFER":
        cp = ref_record.event.get("counterparty")
        if isinstance(cp, dict) and isinstance(cp.get("account_id"), str):
            session.confirmed_fraud_payees.add(cp["account_id"])
