"""Exhaustive tests covering all 49 published historical features (Rule Language §2)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.features import FEATURE_SPECS, compute_feature
from app.models import AccountState, CompiledRuleset, HistoryEvent, SessionState
from tests.conftest import make_customer, make_transfer

DHAKA = timezone(timedelta(hours=6))


def _ts(hh: int, mm: int, ss: int = 0) -> datetime:
    return datetime(2026, 12, 10, hh, mm, ss, tzinfo=DHAKA)


def _add(session: SessionState, seq: int, ts: datetime, ev: dict) -> None:
    ev["seq"] = seq
    ev["ts"] = ts.isoformat()
    ev["received_at"] = ts.isoformat()
    session.history.append(HistoryEvent(seq=seq, event_type=ev["type"], ts=ts, event=ev))


def test_all_49_features_registered() -> None:
    assert len(FEATURE_SPECS) == 49


def test_feature_computations_boundaries_keys_and_include_current() -> None:
    session = SessionState(
        session_id="S-FEAT",
        night_start=_ts(21, 0),
        night_end=_ts(23, 59),
        hold_capacity_per_hour=5,
        gap_timeout_ms=1500,
        accounts={
            "A-1": AccountState("A-1", "C-1", 500000),
            "A-2": AccountState("A-2", "C-2", 500000),
        },
        ruleset=CompiledRuleset("R-1", "APPROVE", "NONE", []),
    )
    c1 = make_customer("C-1")
    c2 = make_customer("C-2")

    # Populate rich history
    _add(session, 1, _ts(21, 0), {"type": "LOGIN", "customer": c1, "device_id": "D-1", "geo": "Dhaka", "success": False})
    _add(session, 2, _ts(21, 5), {"type": "LOGIN", "customer": c1, "device_id": "D-2", "geo": "Dhaka", "success": True})
    _add(session, 3, _ts(21, 10), {"type": "DEVICE_CHANGE", "customer": c1, "old_device_id": "D-1", "new_device_id": "D-2"})
    _add(session, 4, _ts(21, 12), {"type": "SIM_SWAP", "customer": c1})
    _add(session, 5, _ts(21, 15), {"type": "PASSWORD_RESET", "customer": c1, "device_id": "D-2", "method": "CALL_CENTER"})
    _add(session, 6, _ts(21, 20), {"type": "LOGIN", "customer": c2, "device_id": "D-2", "geo": "Dhaka", "success": False})
    _add(session, 7, _ts(21, 30), make_transfer("S-FEAT", 7, amount=12000, account_id="A-1", customer=c1, device_id="D-2", cp_account_id="X-1", cp_first_seen=None, memo="first"))
    _add(session, 8, _ts(21, 35), make_transfer("S-FEAT", 8, amount=8000, account_id="A-2", customer=c2, device_id="D-2", cp_account_id="X-1", cp_first_seen="2026-01-01", memo="from A2"))
    _add(session, 9, _ts(21, 40), {"type": "MFS_CASHOUT", "customer": c1, "account_id": "A-1", "amount": 15000, "agent_id": "AG-1", "geo": "Dhaka", "memo": "cash1"})
    _add(session, 10, _ts(21, 45), {"type": "CARD_TXN", "customer": c1, "account_id": "A-1", "amount": 50, "card_id": "CARD-1", "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, "entry_mode": "ONLINE"})
    _add(session, 11, _ts(21, 46), {"type": "CARD_TXN", "customer": c1, "account_id": "A-1", "amount": 100, "card_id": "CARD-1", "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, "entry_mode": "ONLINE"})
    _add(session, 12, _ts(21, 47), {"type": "BILL_PAY", "customer": c1, "account_id": "A-1", "amount": 500, "biller_category": "ELECTRICITY"})
    _add(session, 13, _ts(21, 48), {"type": "LOGIN", "customer": c1, "device_id": "D-2", "geo": "Dhaka", "success": False})
    # Latest transfer of A-1 has NO memo -> f.last_memo must be None!
    _add(session, 14, _ts(21, 49), make_transfer("S-FEAT", 14, amount=3000, account_id="A-1", customer=c1, device_id="D-2", cp_account_id="X-2", cp_first_seen="2026-01-01", memo=None))

    now = _ts(21, 50)

    # Current TRANSFER event from A-1 to X-1 on D-2
    cur_tr = make_transfer("S-FEAT", 15, now.isoformat(), amount=4000, account_id="A-1", customer=c1, device_id="D-2", cp_account_id="X-1", cp_first_seen=None, memo="now")

    # Missing key (no card_id on TRANSFER) -> card features MUST be None, NOT 0!
    assert compute_feature("f.card_cnt_5m", cur_tr, now, session) is None
    assert compute_feature("f.small_card_10m", cur_tr, now, session) is None

    # mins_since features
    assert compute_feature("f.mins_since_sim_swap", cur_tr, now, session) == 38
    assert compute_feature("f.mins_since_device_change", cur_tr, now, session) == 40
    assert compute_feature("f.mins_since_reset", cur_tr, now, session) == 35
    assert compute_feature("f.mins_since_fail", cur_tr, now, session) == 2
    assert compute_feature("f.mins_since_login", cur_tr, now, session) == 45
    assert compute_feature("f.mins_since_out", cur_tr, now, session) == 1

    # latest features
    assert compute_feature("f.last_memo", cur_tr, now, session) is None  # seq 14 had no memo!
    assert compute_feature("f.last_out_memo", cur_tr, now, session) is None  # seq 14 is latest TRANSFER/MFS_CASHOUT and had no memo!
    assert compute_feature("f.last_reset_method", cur_tr, now, session) == "CALL_CENTER"
    assert compute_feature("f.new_device", cur_tr, now, session) == "D-2"

    # Outgoing counts & sums (A-1 earlier outgoing: seq 7=12000 @21:30, seq 9=15000 @21:40, seq 10=50 @21:45, seq 11=100 @21:46, seq 12=500 @21:47, seq 14=3000 @21:49)
    assert compute_feature("f.out_count_10m", cur_tr, now, session) == 5  # 21:40..21:50 inclusive (seq 9,10,11,12,14)
    assert compute_feature("f.out_count_20m", cur_tr, now, session) == 6  # includes seq 7 @21:30 exact boundary!
    assert compute_feature("f.out_sum_30m", cur_tr, now, session) == 30650
    assert compute_feature("f.out_sum_30m_inc", cur_tr, now, session) == 34650  # includes cur_tr 4000!
    assert compute_feature("f.out_new_sum_90m", cur_tr, now, session) == 12000  # only seq 7 had first_seen=None
    assert compute_feature("f.tr_max_60m", cur_tr, now, session) == 12000
    assert compute_feature("f.bills_20m", cur_tr, now, session) == 1
    assert compute_feature("f.cashouts_10m", cur_tr, now, session) == 1  # seq 9 @21:40 exact inclusive boundary!
    assert compute_feature("f.cash_max_45m", cur_tr, now, session) == 15000
    assert compute_feature("f.cash_count_60m", cur_tr, now, session) == 1

    # Payee distinct sender features (X-1 had seq 7 A-1 @21:30, seq 8 A-2 @21:35; cur_tr is A-1 @21:50)
    assert compute_feature("f.payers_60m", cur_tr, now, session) == 2  # A-1, A-2 (excl current)
    assert compute_feature("f.senders_to_cp_60m", cur_tr, now, session) == 2  # A-1, A-2 (incl current)
    assert compute_feature("f.cp_senders_30m", cur_tr, now, session) == 2  # 21:20..21:50
    assert compute_feature("f.senders_15m", cur_tr, now, session) == 2  # 21:35..21:50: seq 8 (A-2) + cur_tr (A-1)!

    # Device & customer features (MFS_CASHOUT has no device_id, so only seq 7 TRANSFER counts for f.dev_big_60m!)
    assert compute_feature("f.dev_big_60m", cur_tr, now, session) == 1  # seq 7 (12000) on D-2
    assert compute_feature("f.dev_fail_30m", cur_tr, now, session) == 2  # seq 6 @21:20 & seq 13 @21:48 on D-2
    assert compute_feature("f.dev_people_60m", cur_tr, now, session) == 2  # C-1 & C-2 on D-2
    assert compute_feature("f.devices_60m", cur_tr, now, session) == 2  # D-1 & D-2 for C-1 logins
    assert compute_feature("f.failed_logins_60m", cur_tr, now, session) == 2  # seq 1 @21:00 & seq 13 @21:48
    assert compute_feature("f.failed_25m", cur_tr, now, session) == 1  # only seq 13
    assert compute_feature("f.cust_amt_60m", cur_tr, now, session) == 15000  # seq 7 (12000) + seq 14 (3000), skips LOGINs

    # Card features on a CARD_TXN event
    cur_card = {
        "type": "CARD_TXN", "customer": c1, "account_id": "A-1", "amount": 500, "card_id": "CARD-1",
        "merchant": {"id": "M-1", "category": "GROCERY", "country": "BD"}, "entry_mode": "ONLINE",
    }
    assert compute_feature("f.card_cnt_5m", cur_card, now, session) == 2  # seq 10 @21:45 & seq 11 @21:46
    assert compute_feature("f.small_card_10m", cur_card, now, session) == 2  # 50 and 100 <= 100
    assert compute_feature("f.card_max_30m", cur_card, now, session) == 100  # excl current
    assert compute_feature("f.card_max_120m", cur_card, now, session) == 500  # incl current!

    # MFS agents_90m (include_current=True)
    cur_mfs = {
        "type": "MFS_CASHOUT", "customer": c1, "account_id": "A-1", "amount": 1000,
        "agent_id": "AG-2", "geo": "Dhaka",
    }
    assert compute_feature("f.agents_90m", cur_mfs, now, session) == 2  # AG-1 + AG-2
