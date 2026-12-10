"""Strict request validation for POST /decide (Problem Statement §7 & §8.4)."""

from __future__ import annotations

import json
from typing import Any

from app.config import (
    EVENT_TYPES,
    MONEY_TYPES,
    VALID_AGE_BANDS,
    VALID_ENTRY_MODES,
    VALID_RAILS,
    VALID_SEGMENTS,
    VALID_VERDICTS,
)
from app.models import APIError, SessionState
from app.utils import is_strict_bool, is_strict_int, is_strict_str, parse_date, parse_timestamp


def parse_json_body(raw_body: bytes) -> dict[str, Any]:
    """Parse raw request bytes into a JSON object, or raise 400 MALFORMED_JSON."""
    if not raw_body:
        raise APIError(400, "MALFORMED_JSON", "Empty request body")
    try:
        parsed = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise APIError(400, "MALFORMED_JSON", f"Invalid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise APIError(400, "MALFORMED_JSON", "Top-level JSON value must be an object")
    return parsed


def _require_present(obj: dict[str, Any], key: str) -> Any:
    if key not in obj or obj[key] is None:
        raise APIError(400, "MISSING_FIELD", f"Missing required field: {key}")
    return obj[key]


def _require_str(obj: dict[str, Any], key: str, *, allow_empty: bool = False) -> str:
    val = _require_present(obj, key)
    if not is_strict_str(val):
        raise APIError(400, "INVALID_FIELD", f"Field {key} must be a string")
    if not allow_empty and val == "":
        raise APIError(400, "INVALID_FIELD", f"Field {key} must not be empty")
    return val


def _require_int(obj: dict[str, Any], key: str, *, min_value: int | None = None) -> int:
    val = _require_present(obj, key)
    if not is_strict_int(val):
        raise APIError(400, "INVALID_FIELD", f"Field {key} must be an integer")
    if min_value is not None and val < min_value:
        raise APIError(400, "INVALID_FIELD", f"Field {key} must be >= {min_value}")
    return val


def _require_bool(obj: dict[str, Any], key: str) -> bool:
    val = _require_present(obj, key)
    if not is_strict_bool(val):
        raise APIError(400, "INVALID_FIELD", f"Field {key} must be a boolean")
    return val


def _require_enum(obj: dict[str, Any], key: str, allowed: frozenset[str]) -> str:
    val = _require_str(obj, key)
    if val not in allowed:
        raise APIError(400, "INVALID_FIELD", f"Invalid value for {key}: {val!r}")
    return val


def _require_timestamp(obj: dict[str, Any], key: str) -> str:
    val = _require_str(obj, key)
    if parse_timestamp(val) is None:
        raise APIError(400, "INVALID_FIELD", f"Invalid timestamp for {key}: {val!r}")
    return val


def _require_dict(obj: dict[str, Any], key: str) -> dict[str, Any]:
    val = _require_present(obj, key)
    if not isinstance(val, dict):
        raise APIError(400, "INVALID_FIELD", f"Field {key} must be an object")
    return val


def _validate_optional_memo(event: dict[str, Any]) -> None:
    if "memo" in event and event["memo"] is not None:
        if not is_strict_str(event["memo"]):
            raise APIError(400, "INVALID_FIELD", "Field memo must be a string or null")


def _validate_customer(event: dict[str, Any]) -> None:
    cust = _require_dict(event, "customer")
    _require_str(cust, "id")
    _require_enum(cust, "segment", VALID_SEGMENTS)
    _require_enum(cust, "age_band", VALID_AGE_BANDS)
    _require_int(cust, "account_age_days", min_value=0)
    _require_int(cust, "last_active_days", min_value=0)
    _require_int(cust, "avg_monthly_out", min_value=0)
    _require_str(cust, "home_geo")


def _validate_counterparty(event: dict[str, Any]) -> None:
    cp = _require_dict(event, "counterparty")
    _require_str(cp, "account_id")
    _require_str(cp, "bank")
    _require_str(cp, "name", allow_empty=True)
    # Key first_seen is required; its value may be null or YYYY-MM-DD date (Problem Statement §7.6)
    if "first_seen" not in cp:
        raise APIError(400, "MISSING_FIELD", "Missing required field: counterparty.first_seen")
    fs = cp["first_seen"]
    if fs is not None:
        if not is_strict_str(fs) or parse_date(fs) is None:
            raise APIError(400, "INVALID_FIELD", f"Invalid date for counterparty.first_seen: {fs!r}")


def _validate_beneficiary(event: dict[str, Any]) -> None:
    ben = _require_dict(event, "beneficiary")
    _require_str(ben, "account_id")
    _require_str(ben, "bank")
    _require_str(ben, "name", allow_empty=True)


def _validate_merchant(event: dict[str, Any]) -> None:
    merch = _require_dict(event, "merchant")
    _require_str(merch, "id")
    _require_str(merch, "category")
    _require_str(merch, "country")


def _validate_config(event: dict[str, Any]) -> None:
    cfg = _require_dict(event, "config")
    _require_timestamp(cfg, "night_start")
    _require_timestamp(cfg, "night_end")
    _require_int(cfg, "hold_capacity_per_hour", min_value=0)
    _require_int(cfg, "gap_timeout_ms", min_value=0)
    accounts = _require_present(cfg, "accounts")
    if not isinstance(accounts, list):
        raise APIError(400, "INVALID_FIELD", "config.accounts must be an array")
    for idx, acc in enumerate(accounts):
        if not isinstance(acc, dict):
            raise APIError(400, "INVALID_FIELD", f"config.accounts[{idx}] must be an object")
        _require_str(acc, "account_id")
        _require_str(acc, "customer_id")
        _require_int(acc, "balance", min_value=0)
    _validate_ruleset_envelope(cfg, "rules")


def _validate_ruleset_envelope(container: dict[str, Any], key: str) -> None:
    rs = _require_dict(container, key)
    _require_str(rs, "version")
    default = _require_dict(rs, "default")
    _require_str(default, "decision")
    _require_str(default, "reason")
    rules = _require_present(rs, "rules")
    if not isinstance(rules, list):
        raise APIError(400, "INVALID_FIELD", f"{key}.rules must be an array")


def validate_event_schema(event: dict[str, Any]) -> None:
    """
    Validate envelope and event-type fields without mutating any state.
    Raises APIError with exact 400 code on any schema violation.
    """
    # 1. Envelope validation (Problem Statement §7.2)
    _require_str(event, "session_id")
    _require_int(event, "seq", min_value=1)

    ev_type = _require_present(event, "type")
    if not is_strict_str(ev_type):
        raise APIError(400, "INVALID_FIELD", "Field type must be a string")
    if ev_type not in EVENT_TYPES:
        raise APIError(400, "UNKNOWN_TYPE", f"Unknown event type: {ev_type!r}")

    _require_timestamp(event, "ts")
    _require_timestamp(event, "received_at")

    # 2. Event-type-specific field validation (Problem Statement §7.3–7.7)
    if ev_type == "SESSION_START":
        _validate_config(event)
    elif ev_type == "SESSION_END":
        pass
    elif ev_type == "RULES_UPDATE":
        _validate_ruleset_envelope(event, "rules")
    elif ev_type == "ANALYST_VERDICT":
        _require_int(event, "ref_seq", min_value=1)
        _require_enum(event, "verdict", VALID_VERDICTS)
    elif ev_type == "BENEFICIARY_ADD":
        _validate_customer(event)
        _validate_beneficiary(event)
    elif ev_type == "BILL_PAY":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_value=1)
        _require_str(event, "biller_category")
    elif ev_type == "CARD_TXN":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_value=1)
        _require_str(event, "card_id")
        _validate_merchant(event)
        _require_enum(event, "entry_mode", VALID_ENTRY_MODES)
    elif ev_type == "DEVICE_CHANGE":
        _validate_customer(event)
        _require_str(event, "old_device_id")
        _require_str(event, "new_device_id")
    elif ev_type == "LOGIN":
        _validate_customer(event)
        _require_str(event, "device_id")
        _require_str(event, "geo")
        _require_bool(event, "success")
    elif ev_type == "MFS_CASHOUT":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_value=1)
        _require_str(event, "agent_id")
        _require_str(event, "geo")
        _validate_optional_memo(event)
    elif ev_type == "PASSWORD_RESET":
        _validate_customer(event)
        _require_str(event, "device_id")
        _require_str(event, "method")
    elif ev_type == "REMITTANCE_IN":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_value=1)
        _require_str(event, "source_country")
    elif ev_type == "SALARY_CREDIT":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_value=1)
        _require_str(event, "source")
    elif ev_type == "SIM_SWAP":
        _validate_customer(event)
    elif ev_type == "TRANSFER":
        _validate_customer(event)
        _require_str(event, "account_id")
        _require_int(event, "amount", min_value=1)
        _require_enum(event, "rail", VALID_RAILS)
        _require_str(event, "device_id")
        _require_str(event, "geo")
        _validate_counterparty(event)
        _validate_optional_memo(event)


def validate_session_accounts(event: dict[str, Any], session: SessionState) -> None:
    """
    Validate account membership against session's config.accounts (Problem Statement §8.4).
    Raises 400 UNKNOWN_ACCOUNT if account_id or INTERNAL counterparty.account_id is unknown.
    """
    ev_type = event["type"]
    if ev_type in MONEY_TYPES:
        account_id = event["account_id"]
        if account_id not in session.accounts:
            raise APIError(400, "UNKNOWN_ACCOUNT", f"Unknown account_id: {account_id}")
        if ev_type == "TRANSFER" and event["rail"] == "INTERNAL":
            cp_acc = event["counterparty"]["account_id"]
            if cp_acc not in session.accounts:
                raise APIError(400, "UNKNOWN_ACCOUNT", f"Unknown INTERNAL counterparty: {cp_acc}")
