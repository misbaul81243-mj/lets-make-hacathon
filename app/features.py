"""Complete implementation of all 49 published historical features (Rule Language §1.6 & §2)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable

from app.models import HistoryEvent, SessionState
from app.utils import get_dotted_path, is_strict_int

OUTGOING_TYPES = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})


@dataclass(frozen=True)
class FeatureSpec:
    name: str
    agg: str  # "count" | "sum" | "max" | "distinct" | "latest" | "mins_since"
    event_types: frozenset[str]
    key_path: str  # dotted path on event, e.g. "account_id", "customer.id", "card_id", "device_id", "counterparty.account_id"
    window_mins: int | None = None
    include_current: bool = False
    target_path: str | None = None  # field to sum / max / distinct / latest
    predicate: Callable[[dict[str, Any]], bool] | None = None
    empty_value: Any = 0


def _pred_amount_gte_10000(ev: dict[str, Any]) -> bool:
    amt = ev.get("amount")
    return is_strict_int(amt) and amt >= 10000


def _pred_amount_lte_100(ev: dict[str, Any]) -> bool:
    amt = ev.get("amount")
    return is_strict_int(amt) and amt <= 100


def _pred_login_failed(ev: dict[str, Any]) -> bool:
    return ev.get("success") is False


def _pred_login_succeeded(ev: dict[str, Any]) -> bool:
    return ev.get("success") is True


def _pred_cp_first_seen_missing(ev: dict[str, Any]) -> bool:
    return get_dotted_path(ev, "counterparty.first_seen") is None


def _build_feature_specs() -> dict[str, FeatureSpec]:
    specs: list[FeatureSpec] = [
        # Page 11
        FeatureSpec(
            name="f.agents_90m",
            agg="distinct",
            event_types=frozenset({"MFS_CASHOUT"}),
            key_path="account_id",
            window_mins=90,
            include_current=True,
            target_path="agent_id",
            empty_value=0,
        ),
        FeatureSpec(
            name="f.bills_20m",
            agg="count",
            event_types=frozenset({"BILL_PAY"}),
            key_path="account_id",
            window_mins=20,
            include_current=False,
            empty_value=0,
        ),
        FeatureSpec(
            name="f.card_30m",
            agg="count",
            event_types=frozenset({"CARD_TXN"}),
            key_path="card_id",
            window_mins=30,
            include_current=False,
            empty_value=0,
        ),
        # Page 12
        FeatureSpec(
            name="f.card_cnt_5m",
            agg="count",
            event_types=frozenset({"CARD_TXN"}),
            key_path="card_id",
            window_mins=5,
            include_current=False,
            empty_value=0,
        ),
        FeatureSpec(
            name="f.card_count_10m",
            agg="count",
            event_types=frozenset({"CARD_TXN"}),
            key_path="card_id",
            window_mins=10,
            include_current=False,
            empty_value=0,
        ),
        FeatureSpec(
            name="f.card_max_120m",
            agg="max",
            event_types=frozenset({"CARD_TXN"}),
            key_path="card_id",
            window_mins=120,
            include_current=True,
            target_path="amount",
            empty_value=None,
        ),
        FeatureSpec(
            name="f.card_max_30m",
            agg="max",
            event_types=frozenset({"CARD_TXN"}),
            key_path="card_id",
            window_mins=30,
            include_current=False,
            target_path="amount",
            empty_value=None,
        ),
        FeatureSpec(
            name="f.card_txn_15m",
            agg="count",
            event_types=frozenset({"CARD_TXN"}),
            key_path="card_id",
            window_mins=15,
            include_current=False,
            empty_value=0,
        ),
        FeatureSpec(
            name="f.cash_count_60m",
            agg="count",
            event_types=frozenset({"MFS_CASHOUT"}),
            key_path="customer.id",
            window_mins=60,
            include_current=False,
            empty_value=0,
        ),
        FeatureSpec(
            name="f.cash_max_45m",
            agg="max",
            event_types=frozenset({"MFS_CASHOUT"}),
            key_path="account_id",
            window_mins=45,
            include_current=False,
            target_path="amount",
            empty_value=None,
        ),
        FeatureSpec(
            name="f.cashouts_10m",
            agg="count",
            event_types=frozenset({"MFS_CASHOUT"}),
            key_path="account_id",
            window_mins=10,
            include_current=False,
            empty_value=0,
        ),
        FeatureSpec(
            name="f.cp_senders_30m",
            agg="distinct",
            event_types=frozenset({"TRANSFER"}),
            key_path="counterparty.account_id",
            window_mins=30,
            include_current=True,
            target_path="account_id",
            empty_value=0,
        ),
        FeatureSpec(
            name="f.cust_amt_60m",
            agg="sum",
            event_types=frozenset({"TRANSFER", "LOGIN"}),
            key_path="customer.id",
            window_mins=60,
            include_current=False,
            target_path="amount",
            empty_value=0,
        ),
        FeatureSpec(
            name="f.dev_big_60m",
            agg="count",
            event_types=frozenset({"TRANSFER", "MFS_CASHOUT"}),
            key_path="device_id",
            window_mins=60,
            include_current=False,
            predicate=_pred_amount_gte_10000,
            empty_value=0,
        ),
        FeatureSpec(
            name="f.dev_fail_30m",
            agg="count",
            event_types=frozenset({"LOGIN"}),
            key_path="device_id",
            window_mins=30,
            include_current=False,
            predicate=_pred_login_failed,
            empty_value=0,
        ),
        # Page 13
        FeatureSpec(
            name="f.dev_people_60m",
            agg="distinct",
            event_types=frozenset({"LOGIN", "TRANSFER"}),
            key_path="device_id",
            window_mins=60,
            include_current=False,
            target_path="customer.id",
            empty_value=0,
        ),
        FeatureSpec(
            name="f.devices_60m",
            agg="distinct",
            event_types=frozenset({"LOGIN"}),
            key_path="customer.id",
            window_mins=60,
            include_current=False,
            target_path="device_id",
            empty_value=0,
        ),
        FeatureSpec(
            name="f.failed_25m",
            agg="count",
            event_types=frozenset({"LOGIN"}),
            key_path="customer.id",
            window_mins=25,
            include_current=False,
            predicate=_pred_login_failed,
            empty_value=0,
        ),
        FeatureSpec(
            name="f.last_memo",
            agg="latest",
            event_types=frozenset({"TRANSFER"}),
            key_path="account_id",
            target_path="memo",
            empty_value=None,
        ),
        FeatureSpec(
            name="f.last_out_memo",
            agg="latest",
            event_types=frozenset({"TRANSFER", "MFS_CASHOUT"}),
            key_path="account_id",
            target_path="memo",
            empty_value=None,
        ),
        FeatureSpec(
            name="f.last_reset_method",
            agg="latest",
            event_types=frozenset({"PASSWORD_RESET"}),
            key_path="customer.id",
            target_path="method",
            empty_value=None,
        ),
        FeatureSpec(
            name="f.mins_since_device_change",
            agg="mins_since",
            event_types=frozenset({"DEVICE_CHANGE"}),
            key_path="customer.id",
            empty_value=None,
        ),
        FeatureSpec(
            name="f.mins_since_fail",
            agg="mins_since",
            event_types=frozenset({"LOGIN"}),
            key_path="customer.id",
            predicate=_pred_login_failed,
            empty_value=None,
        ),
        FeatureSpec(
            name="f.mins_since_login",
            agg="mins_since",
            event_types=frozenset({"LOGIN"}),
            key_path="customer.id",
            predicate=_pred_login_succeeded,
            empty_value=None,
        ),
        FeatureSpec(
            name="f.mins_since_out",
            agg="mins_since",
            event_types=OUTGOING_TYPES,
            key_path="account_id",
            empty_value=None,
        ),
        FeatureSpec(
            name="f.mins_since_reset",
            agg="mins_since",
            event_types=frozenset({"PASSWORD_RESET"}),
            key_path="customer.id",
            empty_value=None,
        ),
        FeatureSpec(
            name="f.mins_since_sim_swap",
            agg="mins_since",
            event_types=frozenset({"SIM_SWAP"}),
            key_path="customer.id",
            empty_value=None,
        ),
        # Page 14
        FeatureSpec(
            name="f.new_device",
            agg="latest",
            event_types=frozenset({"DEVICE_CHANGE"}),
            key_path="customer.id",
            target_path="new_device_id",
            empty_value=None,
        ),
        FeatureSpec(
            name="f.out_cnt_60m",
            agg="count",
            event_types=OUTGOING_TYPES,
            key_path="account_id",
            window_mins=60,
            include_current=False,
            empty_value=0,
        ),
        FeatureSpec(
            name="f.out_new_sum_90m",
            agg="sum",
            event_types=frozenset({"TRANSFER"}),
            key_path="account_id",
            window_mins=90,
            include_current=False,
            target_path="amount",
            predicate=_pred_cp_first_seen_missing,
            empty_value=0,
        ),
        FeatureSpec(
            name="f.out_sum_30m_inc",
            agg="sum",
            event_types=OUTGOING_TYPES,
            key_path="account_id",
            window_mins=30,
            include_current=True,
            target_path="amount",
            empty_value=0,
        ),
        FeatureSpec(
            name="f.payers_60m",
            agg="distinct",
            event_types=frozenset({"TRANSFER"}),
            key_path="counterparty.account_id",
            window_mins=60,
            include_current=False,
            target_path="account_id",
            empty_value=0,
        ),
        FeatureSpec(
            name="f.senders_15m",
            agg="distinct",
            event_types=frozenset({"TRANSFER"}),
            key_path="counterparty.account_id",
            window_mins=15,
            include_current=True,
            target_path="account_id",
            empty_value=0,
        ),
        FeatureSpec(
            name="f.senders_to_cp_60m",
            agg="distinct",
            event_types=frozenset({"TRANSFER"}),
            key_path="counterparty.account_id",
            window_mins=60,
            include_current=True,
            target_path="account_id",
            empty_value=0,
        ),
        FeatureSpec(
            name="f.small_card_10m",
            agg="count",
            event_types=frozenset({"CARD_TXN"}),
            key_path="card_id",
            window_mins=10,
            include_current=False,
            predicate=_pred_amount_lte_100,
            empty_value=0,
        ),
        # Page 15
        FeatureSpec(
            name="f.tr_max_60m",
            agg="max",
            event_types=frozenset({"TRANSFER"}),
            key_path="account_id",
            window_mins=60,
            include_current=False,
            target_path="amount",
            empty_value=None,
        ),
    ]

    # Parameterized {N} features (Rule Language §2)
    for n in (20, 30, 45, 60):
        specs.append(
            FeatureSpec(
                name=f"f.failed_logins_{n}m",
                agg="count",
                event_types=frozenset({"LOGIN"}),
                key_path="customer.id",
                window_mins=n,
                include_current=False,
                predicate=_pred_login_failed,
                empty_value=0,
            )
        )

    for n in (10, 15, 20, 25, 30):
        specs.append(
            FeatureSpec(
                name=f"f.out_count_{n}m",
                agg="count",
                event_types=OUTGOING_TYPES,
                key_path="account_id",
                window_mins=n,
                include_current=False,
                empty_value=0,
            )
        )

    for n in (15, 30, 60, 90):
        specs.append(
            FeatureSpec(
                name=f"f.out_sum_{n}m",
                agg="sum",
                event_types=OUTGOING_TYPES,
                key_path="account_id",
                window_mins=n,
                include_current=False,
                target_path="amount",
                empty_value=0,
            )
        )

    return {s.name: s for s in specs}


FEATURE_SPECS: dict[str, FeatureSpec] = _build_feature_specs()
PUBLISHED_FEATURES: frozenset[str] = frozenset(FEATURE_SPECS.keys())


def _event_qualifies(
    ev: dict[str, Any],
    ev_type: str,
    spec: FeatureSpec,
    current_key: Any,
) -> bool:
    if ev_type not in spec.event_types:
        return False
    past_key = get_dotted_path(ev, spec.key_path)
    if past_key is None or type(past_key) is not type(current_key) or past_key != current_key:
        return False
    if spec.predicate is not None and not spec.predicate(ev):
        return False
    return True


def compute_feature(
    feature_name: str,
    event: dict[str, Any],
    event_ts: datetime,
    session: SessionState,
) -> Any:
    """
    Compute a published feature for the current event from session.history.
    Returns None if the feature is undefined or missing.
    """
    spec = FEATURE_SPECS.get(feature_name)
    if spec is None:
        return None

    # Rule Language §1.6 item 3:
    # If the current event has no value at the feature's key, the feature is missing.
    current_key = get_dotted_path(event, spec.key_path)
    if current_key is None:
        return None

    history: list[HistoryEvent] = session.history

    # Unwindowed "latest" and "mins_since" features scan backward for the latest matching earlier event
    if spec.agg == "latest":
        for item in reversed(history):
            if _event_qualifies(item.event, item.event_type, spec, current_key):
                assert spec.target_path is not None
                return get_dotted_path(item.event, spec.target_path)
        return None

    if spec.agg == "mins_since":
        for item in reversed(history):
            if _event_qualifies(item.event, item.event_type, spec, current_key):
                delta_seconds = int((event_ts - item.ts).total_seconds())
                if delta_seconds < 0:
                    return 0
                return delta_seconds // 60
        return None

    # Windowed features: [t - W, t], both ends included
    assert spec.window_mins is not None
    window_start = event_ts - timedelta(minutes=spec.window_mins)

    qualifying: list[dict[str, Any]] = []
    for item in reversed(history):
        if item.ts < window_start:
            # History is strictly ordered by seq (and ts strictly increases with seq)
            break
        if item.ts > event_ts:
            continue
        if _event_qualifies(item.event, item.event_type, spec, current_key):
            qualifying.append(item.event)

    if spec.include_current and _event_qualifies(event, event["type"], spec, current_key):
        qualifying.append(event)

    if spec.agg == "count":
        return len(qualifying)

    if spec.agg == "sum":
        assert spec.target_path is not None
        total = 0
        for ev in qualifying:
            val = get_dotted_path(ev, spec.target_path)
            if is_strict_int(val):
                total += val
        return total

    if spec.agg == "max":
        assert spec.target_path is not None
        best: int | None = None
        for ev in qualifying:
            val = get_dotted_path(ev, spec.target_path)
            if is_strict_int(val):
                if best is None or val > best:
                    best = val
        return best

    if spec.agg == "distinct":
        assert spec.target_path is not None
        seen: set[tuple[type, Any]] = set()
        for ev in qualifying:
            val = get_dotted_path(ev, spec.target_path)
            if val is not None:
                seen.add((type(val), val))
        return len(seen)

    return None
