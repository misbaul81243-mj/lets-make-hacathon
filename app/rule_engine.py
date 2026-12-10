"""Deterministic rule evaluator (Rule Language §1.3–§1.5)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from app.config import DECISION_SEVERITY
from app.facts import compute_graded_facts, resolve_fact
from app.models import CompiledRule, CompiledRuleset, SessionState
from app.utils import (
    is_strict_int,
    is_strict_str,
    normalize_text_nfc_lower,
    strict_json_equal,
)


@dataclass
class RuleEvalResult:
    decision: str
    reason_codes: list[str]
    matched_rules: list[str]
    should_freeze: bool
    facts: dict[str, Any]


def evaluate_leaf(fact_val: Any, op: str, value: Any) -> bool:
    """Evaluate a single leaf condition with strict JSON types and missing-fact semantics."""
    if op == "is_missing":
        return fact_val is None

    # Rule Language §1.4: For every operator except is_missing, missing/null is always False
    if fact_val is None:
        return False

    if op == "eq":
        if type(fact_val) is not type(value):
            return False
        return bool(fact_val == value)

    if op == "neq":
        # Same JSON type required; type mismatch returns False (Rule Language §1.4)
        if type(fact_val) is not type(value):
            return False
        return bool(fact_val != value)

    if op in ("gt", "gte", "lt", "lte"):
        if not is_strict_int(fact_val) or not is_strict_int(value):
            return False
        if op == "gt":
            return fact_val > value
        if op == "gte":
            return fact_val >= value
        if op == "lt":
            return fact_val < value
        return fact_val <= value

    if op == "in":
        if not isinstance(value, list):
            return False
        return any(strict_json_equal(fact_val, elem) for elem in value)

    if op == "not_in":
        if not isinstance(value, list):
            return False
        return not any(strict_json_equal(fact_val, elem) for elem in value)

    if op == "contains_any":
        if not is_strict_str(fact_val) or not isinstance(value, list):
            return False
        if not value:
            return False
        norm_fact = normalize_text_nfc_lower(fact_val)
        for elem in value:
            if is_strict_str(elem):
                if normalize_text_nfc_lower(elem) in norm_fact:
                    return True
        return False

    return False


def evaluate_condition(
    condition: dict[str, Any],
    event: dict[str, Any],
    event_ts: datetime,
    session: SessionState,
    fact_cache: dict[str, Any],
) -> bool:
    """Recursively evaluate a compiled condition tree. Always returns bool."""
    if "fact" in condition:
        fact_val = resolve_fact(condition["fact"], event, event_ts, session, fact_cache)
        return evaluate_leaf(fact_val, condition["op"], condition.get("value"))

    if "all" in condition:
        children = condition["all"]
        return all(evaluate_condition(c, event, event_ts, session, fact_cache) for c in children)

    if "any" in condition:
        children = condition["any"]
        return any(evaluate_condition(c, event, event_ts, session, fact_cache) for c in children)

    if "not" in condition:
        return not evaluate_condition(condition["not"], event, event_ts, session, fact_cache)

    return False


def evaluate_ruleset(
    ruleset: CompiledRuleset,
    event: dict[str, Any],
    event_ts: datetime,
    session: SessionState,
) -> RuleEvalResult:
    """
    Evaluate all enabled rules in (priority, id) order.
    Computes graded facts for every enabled rule of the live ruleset.
    """
    fact_cache: dict[str, Any] = {}
    graded_facts = compute_graded_facts(ruleset, event, event_ts, session, fact_cache)

    matched: list[CompiledRule] = []
    for rule in ruleset.enabled_rules_sorted():
        if evaluate_condition(rule.when, event, event_ts, session, fact_cache):
            matched.append(rule)
            if rule.stop:
                break

    if not matched:
        return RuleEvalResult(
            decision=ruleset.default_decision,
            reason_codes=[ruleset.default_reason],
            matched_rules=[],
            should_freeze=False,
            facts=graded_facts,
        )

    matched_ids = [r.id for r in matched]
    # Strictest decision wins: DECLINE > HOLD > APPROVE
    final_decision = max(matched, key=lambda r: DECISION_SEVERITY[r.then.decision]).then.decision

    # Collect reason codes in evaluation order, deduplicating and excluding NONE if non-NONE exists
    reasons: list[str] = []
    for r in matched:
        code = r.then.reason
        if code != "NONE" and code not in reasons:
            reasons.append(code)
    if not reasons:
        reasons = ["NONE"]

    should_freeze = (
        final_decision == "DECLINE"
        and any(r.then.decision == "DECLINE" and r.then.freeze for r in matched)
    )

    return RuleEvalResult(
        decision=final_decision,
        reason_codes=reasons,
        matched_rules=matched_ids,
        should_freeze=should_freeze,
        facts=graded_facts,
    )
