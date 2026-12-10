"""Tests for strict rule evaluation semantics (Rule Language §1.3–1.5)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.models import AccountState, CompiledRule, CompiledRuleset, RuleOutcome, SessionState
from app.rule_engine import evaluate_leaf, evaluate_ruleset
from tests.conftest import make_transfer

DHAKA = timezone(timedelta(hours=6))


def _make_session(rules: list[CompiledRule]) -> SessionState:
    ts = datetime(2026, 12, 10, 22, 0, 0, tzinfo=DHAKA)
    return SessionState(
        session_id="S-ENG",
        night_start=ts,
        night_end=ts + timedelta(hours=6),
        hold_capacity_per_hour=5,
        gap_timeout_ms=1500,
        accounts={"A-1": AccountState("A-1", "C-1", 100000)},
        ruleset=CompiledRuleset("R-1", "APPROVE", "NONE", rules),
    )


def test_strict_types_and_missing_semantics() -> None:
    # Booleans are NOT numbers
    assert evaluate_leaf(True, "eq", 1) is False
    assert evaluate_leaf(False, "eq", 0) is False
    assert evaluate_leaf(True, "neq", 1) is False  # Type mismatch on neq -> False!
    assert evaluate_leaf(True, "gt", 0) is False
    assert evaluate_leaf(1, "in", [True, "1"]) is False
    assert evaluate_leaf(True, "not_in", [1, "true"]) is True

    # Missing/null is False for ALL operators except is_missing (including neq and not_in!)
    assert evaluate_leaf(None, "is_missing", None) is True
    assert evaluate_leaf("", "is_missing", None) is False  # Empty string is present!
    assert evaluate_leaf(None, "neq", "BD") is False
    assert evaluate_leaf(None, "not_in", ["BD"]) is False
    assert evaluate_leaf(None, "not_in", []) is False
    assert evaluate_leaf("BD", "not_in", []) is True
    assert evaluate_leaf("BD", "in", []) is False

    # Case-sensitive eq/neq without trimming
    assert evaluate_leaf("Cash", "eq", "Cash") is True
    assert evaluate_leaf("Cash", "eq", "cash") is False
    assert evaluate_leaf("Cash ", "eq", "Cash") is False

    # contains_any: Unicode NFC + lower-case, empty list false, empty string matches present string
    assert evaluate_leaf("Cafe\u0301 Bonus", "contains_any", ["caf\u00e9"]) is True
    assert evaluate_leaf("hello", "contains_any", []) is False
    assert evaluate_leaf("hello", "contains_any", [""]) is True
    assert evaluate_leaf(12345, "contains_any", ["123"]) is False

    # >32-bit integers
    big = 10**15
    assert evaluate_leaf(big, "gte", 10**15 - 1) is True


def test_priority_tiebreak_stop_disabled_and_combining() -> None:
    rules = [
        CompiledRule(
            id="R-B", priority=10, enabled=True,
            when={"all": []},
            then=RuleOutcome("HOLD", "ACCOUNT_TAKEOVER", False),
            stop=False, referenced_facts=[],
        ),
        CompiledRule(
            id="R-A", priority=10, enabled=True,
            when={"all": []},
            then=RuleOutcome("HOLD", "MULE_ACTIVITY", False),
            stop=False, referenced_facts=[],
        ),
        CompiledRule(
            id="R-DISABLED", priority=1, enabled=False,
            when={"all": []},
            then=RuleOutcome("DECLINE", "CARD_TESTING", True),
            stop=True, referenced_facts=["account.balance"],
        ),
        CompiledRule(
            id="R-C", priority=20, enabled=True,
            when={"not": {"fact": "event.merchant.country", "op": "eq", "value": "BD"}},
            then=RuleOutcome("DECLINE", "DORMANT_REACTIVATION", True),
            stop=True, referenced_facts=["event.merchant.country"],
        ),
        CompiledRule(
            id="R-AFTER-STOP", priority=30, enabled=True,
            when={"all": []},
            then=RuleOutcome("APPROVE", "NONE", False),
            stop=False, referenced_facts=[],
        ),
    ]
    session = _make_session(rules)
    ev = make_transfer("S-ENG", seq=2, amount=5000)
    ts = datetime(2026, 12, 10, 22, 5, 0, tzinfo=DHAKA)

    res = evaluate_ruleset(session.ruleset, ev, ts, session)
    # R-DISABLED skipped (and its account.balance NOT in facts!)
    # Priority 10 tie-break by id: R-A before R-B
    # R-C matches (not of missing eq -> not False -> True) and stops before R-AFTER-STOP!
    assert res.matched_rules == ["R-A", "R-B", "R-C"]
    assert res.decision == "DECLINE"
    assert res.reason_codes == ["MULE_ACTIVITY", "ACCOUNT_TAKEOVER", "DORMANT_REACTIVATION"]
    assert res.should_freeze is True
    assert res.facts == {}
