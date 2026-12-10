"""Utility helpers for timestamps, strict JSON types, canonicalization, and paths."""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, datetime
from typing import Any

from app.config import DHAKA_TZ

TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Sentinel representing a missing fact (distinct from None when needed, though both evaluate as missing)
MISSING = object()


def is_strict_int(value: Any) -> bool:
    """Return True if value is an int and NOT a bool."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_strict_bool(value: Any) -> bool:
    """Return True if value is strictly a bool."""
    return isinstance(value, bool)


def is_strict_str(value: Any) -> bool:
    """Return True if value is strictly a str."""
    return isinstance(value, str)


def parse_timestamp(value: Any) -> datetime | None:
    """Parse strict Bangladesh timestamp YYYY-MM-DDTHH:MM:SS+06:00."""
    if not isinstance(value, str) or not TIMESTAMP_RE.match(value):
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt.astimezone(DHAKA_TZ)


def parse_date(value: Any) -> date | None:
    """Parse strict YYYY-MM-DD calendar date."""
    if not isinstance(value, str) or not DATE_RE.match(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def canonical_json(payload: Any) -> str:
    """Produce a deterministic, type-strict canonical JSON string for payload equality."""
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def normalize_text_nfc_lower(text: str) -> str:
    """Apply Unicode NFC normalization and lower-casing (Rule Language §1.4 contains_any)."""
    return unicodedata.normalize("NFC", text).lower()


def get_dotted_path(obj: dict[str, Any], path: str) -> Any:
    """
    Read a dotted path from a dict (e.g. 'customer.segment' or 'counterparty.first_seen').
    Returns None if any segment is missing, not a dict, or value is None.
    Note: empty string "" is present and returned as "".
    Array elements cannot be addressed.
    """
    current: Any = obj
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
        if current is None:
            return None
    if isinstance(current, list):
        return None
    return current


def strict_json_equal(a: Any, b: Any) -> bool:
    """Strict JSON equality where booleans are NOT equal to integers (True != 1, False != 0)."""
    if type(a) is not type(b):
        return False
    return a == b
