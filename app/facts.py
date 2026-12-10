"""Built-in facts, event fields, and fact resolution for rule evaluation (Rule Language §1.5 & §2)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.config import BUILTIN_FACTS, EVENT_FIELD_KEYWORDS, MONEY_OUT_TYPES
from app.features import PUBLISHED_FEATURES, compute_feature
from app.models import CompiledRuleset, SessionState
from app.utils import get_dotted_path, parse_date

ALL_PUBLISHED_KEYWORDS: frozenset[str] = (
    EVENT_FIELD_KEYWORDS | BUILTIN_FACTS | PUBLISHED_FEATURES
)


def compute_builtin_fact(
    fact_name: str,
    event: dict[str, Any],
    event_ts: datetime,
    session: SessionState,
) -> Any:
    """Compute one of the 8 built-in facts (Rule Language §1.5 & §2)."""
    ev_type = event["type"]

    if fact_name == "account.balance":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        acc = session.accounts.get(event["account_id"])
        return acc.balance if acc is not None else None

    if fact_name == "txn.hour":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        return event_ts.hour

    if fact_name == "txn.geo_is_home":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        geo = event.get("geo")
        home_geo = get_dotted_path(event, "customer.home_geo")
        if geo is None or home_geo is None:
            return None
        return geo == home_geo

    if fact_name == "txn.amount_pct_of_monthly_avg":
        if ev_type not in MONEY_OUT_TYPES:
            return None
        amount = event.get("amount")
        avg_out = get_dotted_path(event, "customer.avg_monthly_out")
        if amount is None or avg_out is None:
            return None
        return (amount * 100) // max(1, avg_out)

    # Counterparty facts are TRANSFER only; missing on every other event
    if ev_type != "TRANSFER":
        return None

    cp = event.get("counterparty")
    if not isinstance(cp, dict):
        return None

    if fact_name == "counterparty.is_new":
        return cp.get("first_seen") is None

    if fact_name == "counterparty.first_seen_days":
        fs = cp.get("first_seen")
        if fs is None:
            return None
        fs_date = parse_date(fs)
        if fs_date is None:
            return None
        return (event_ts.date() - fs_date).days

    if fact_name == "counterparty.confirmed_fraud":
        cp_acc = cp.get("account_id")
        if cp_acc is None:
            return None
        return cp_acc in session.confirmed_fraud_payees

    if fact_name == "counterparty.mins_since_beneficiary_add":
        cust_id = get_dotted_path(event, "customer.id")
        cp_acc = cp.get("account_id")
        if cust_id is None or cp_acc is None:
            return None
        for item in reversed(session.history):
            if item.event_type != "BENEFICIARY_ADD":
                continue
            past_cust = get_dotted_path(item.event, "customer.id")
            past_ben = get_dotted_path(item.event, "beneficiary.account_id")
            if past_cust == cust_id and past_ben == cp_acc:
                delta_seconds = int((event_ts - item.ts).total_seconds())
                if delta_seconds < 0:
                    return 0
                return delta_seconds // 60
        return None

    return None


def resolve_fact(
    fact_name: str,
    event: dict[str, Any],
    event_ts: datetime,
    session: SessionState,
    cache: dict[str, Any] | None = None,
) -> Any:
    """
    Resolve any fact keyword (event.*, built-in fact, or f.* feature).
    Any name not in the official keyword table counts as missing (None).
    """
    if cache is not None and fact_name in cache:
        return cache[fact_name]

    if fact_name.startswith("event."):
        if fact_name not in EVENT_FIELD_KEYWORDS:
            val = None
        else:
            val = get_dotted_path(event, fact_name[len("event."):])
    elif fact_name in BUILTIN_FACTS:
        val = compute_builtin_fact(fact_name, event, event_ts, session)
    elif fact_name in PUBLISHED_FEATURES:
        val = compute_feature(fact_name, event, event_ts, session)
    else:
        val = None

    if cache is not None:
        cache[fact_name] = val
    return val


def collect_condition_facts(condition: dict[str, Any], out: list[str]) -> None:
    """Collect all fact names referenced in a condition tree in traversal order."""
    if "fact" in condition:
        fact_name = condition["fact"]
        if fact_name not in out:
            out.append(fact_name)
    elif "all" in condition:
        for child in condition["all"]:
            collect_condition_facts(child, out)
    elif "any" in condition:
        for child in condition["any"]:
            collect_condition_facts(child, out)
    elif "not" in condition:
        collect_condition_facts(condition["not"], out)


def compute_graded_facts(
    ruleset: CompiledRuleset,
    event: dict[str, Any],
    event_ts: datetime,
    session: SessionState,
    cache: dict[str, Any],
) -> dict[str, Any]:
    """
    Compute the `facts` dictionary for a money-out event that reached the rule engine
    (Problem Statement §8.2):
    - Every feature and every built-in fact read by ANY enabled rule of the live ruleset
    - null (None) for missing values
    - Never echo event.* fields, disabled rules' facts, or unread features
    - Leave out unknown names not in the keyword table
    """
    graded: dict[str, Any] = {}
    for rule in ruleset.enabled_rules_sorted():
        for fact_name in rule.referenced_facts:
            if fact_name in BUILTIN_FACTS or fact_name in PUBLISHED_FEATURES:
                if fact_name not in graded:
                    graded[fact_name] = resolve_fact(fact_name, event, event_ts, session, cache)
    return graded
