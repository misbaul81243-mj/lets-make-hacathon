"""Tests for deterministic English rule parser and compiler (Rule Language §1.7–1.8)."""

from __future__ import annotations

import httpx
import pytest

from app.rule_parser import parse_english_rule
from tests.conftest import make_session_start, make_transfer


def test_parse_night0_r1_and_r2_rules() -> None:
    r1_text = (
        "If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee "
        "they have never paid before, and on top of both of those either the amount is 50000 Taka "
        "or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, "
        "card payments or bill payments) in the 10 minutes before this one, then decline it as an "
        "account takeover, freeze the account, and don't check any further rules."
    )
    when, out, stop = parse_english_rule(r1_text)
    assert when == {
        "all": [
            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            {"fact": "counterparty.is_new", "op": "eq", "value": True},
            {
                "any": [
                    {"fact": "event.amount", "op": "gte", "value": 50000},
                    {"fact": "f.out_count_10m", "op": "gte", "value": 1},
                ]
            },
        ]
    }
    assert out.decision == "DECLINE"
    assert out.reason == "ACCOUNT_TAKEOVER"
    assert out.freeze is True
    assert stop is True

    r2_text = (
        "Decline it as an account takeover and freeze the account when three things come together: "
        "the customer's latest SIM swap was 60 minutes ago or less, it's a transfer to a payee this "
        "customer has never paid before, and either the amount is at least 50000 Taka or this account "
        "already made at least 1 outgoing payment (a transfer, MFS cash-out, card payment or bill payment) "
        "in the 10 minutes before this one. Once that matches, don't check any further rules."
    )
    when2, out2, stop2 = parse_english_rule(r2_text)
    assert when2 == when
    assert out2 == out
    assert stop2 is True

    r3_text = (
        "If the customer has failed to log in 2 or more times in the 45 minutes before this event, "
        "and their SIM was swapped 60 minutes ago or less, hold it for the analysts as an account "
        "takeover, and keep checking the rest."
    )
    when3, out3, stop3 = parse_english_rule(r3_text)
    assert when3 == {
        "all": [
            {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
        ]
    }
    assert out3.decision == "HOLD"
    assert out3.reason == "ACCOUNT_TAKEOVER"
    assert out3.freeze is False
    assert stop3 is False


def test_parse_nested_not_lists_bangla_and_typed_mismatches() -> None:
    # Nested not + contains_any with Bangla + none of 1-element list
    text1 = (
        'If the memo contains any of these, ignoring case: "জরুরি", "Cash", "lottery", '
        'and it is not the case that the merchant\'s country is none of these: "BD", '
        'then hold it for the analysts as a social engineering scam, and keep checking the rest.'
    )
    when1, out1, stop1 = parse_english_rule(text1)
    assert when1 == {
        "all": [
            {"fact": "event.memo", "op": "contains_any", "value": ["জরুরি", "Cash", "lottery"]},
            {"not": {"fact": "event.merchant.country", "op": "not_in", "value": ["BD"]}},
        ]
    }
    assert out1.decision == "HOLD" and out1.reason == "SOCIAL_ENGINEERING_SCAM" and stop1 is False

    # Typed mismatch: "the number 1" on boolean fact (Rule Language §1.4 & §1.7)
    text2 = (
        "If whether the payee is new equals the number 1, "
        "decline it as mule activity, and don't check any further rules."
    )
    when2, out2, stop2 = parse_english_rule(text2)
    assert when2 == {"fact": "counterparty.is_new", "op": "eq", "value": 1}
    assert type(when2["value"]) is int

    # Typed mismatch: "the string \"7000\"" on numeric fact
    text3 = (
        'If the amount is equal to the string "7000", '
        "approve it with no fraud reason, and keep checking the rest."
    )
    when3, out3, stop3 = parse_english_rule(text3)
    assert when3 == {"fact": "event.amount", "op": "eq", "value": "7000"}
    assert type(when3["value"]) is str

    # Empty all / empty value list
    text4 = (
        "If all of an empty list of conditions are met, which is always true, "
        "approve it with no fraud reason, and don't check any further rules."
    )
    when4, out4, stop4 = parse_english_rule(text4)
    assert when4 == {"all": []}

    text5 = (
        "If the merchant's category is one of an empty list of values, which is never true, "
        "decline it as card testing, and keep checking the rest."
    )
    when5, _, _ = parse_english_rule(text5)
    assert when5 == {"fact": "event.merchant.category", "op": "in", "value": []}


def test_parse_unknown_fact_and_unsupported_window() -> None:
    # Rule Language §1.6 item 5: undefined risk score or unsupported window compiles to missing fact
    text1 = (
        "If the customer's risk score is 80 or more, "
        "decline it as account takeover, and don't check any further rules."
    )
    when1, _, _ = parse_english_rule(text1)
    assert when1 == {"fact": "__unknown__", "op": "gte", "value": 80}

    # 40m is NOT a published window for f.out_count_{N}m
    text2 = (
        "If the account has sent 2 or more outgoing payments (transfers, MFS cash-outs, "
        "card payments or bill payments) in the 40 minutes before this one, "
        "hold it as mule activity, and keep checking the rest."
    )
    when2, _, _ = parse_english_rule(text2)
    assert when2 == {"fact": "__unknown__", "op": "gte", "value": 2}


def test_parse_enum_plain_words_and_special_features() -> None:
    text = (
        "If all of these: the customer is aged 60 or more, it is sent by RTGS, "
        "the card has made 3 or more earlier card payments whose amount is at most 100 Taka "
        "in the 10 minutes before this event, and the device has made 2 or more earlier "
        "transfers or MFS cash-outs whose amount is at least 10000 Taka in the 60 minutes "
        "before this event, then decline it as card testing, and don't check any further rules."
    )
    when, out, stop = parse_english_rule(text)
    assert when == {
        "all": [
            {"fact": "event.customer.age_band", "op": "eq", "value": "60+"},
            {"fact": "event.rail", "op": "eq", "value": "RTGS"},
            {"fact": "f.small_card_10m", "op": "gte", "value": 3},
            {"fact": "f.dev_big_60m", "op": "gte", "value": 2},
        ]
    }
    assert out.decision == "DECLINE" and out.reason == "CARD_TESTING" and stop is True


@pytest.mark.asyncio
async def test_422_compilation_failed_behavior(client: httpx.AsyncClient) -> None:
    # Failed SESSION_START -> 422, takes seq 1, night exists with empty rules & default decision
    bad_start = make_session_start(
        "S-422",
        default_decision="APPROVE",
        default_reason="NONE",
        rules=[{"id": "R-BAD", "priority": 1, "enabled": True, "text": "completely unparseable gibberish"}],
    )
    r1 = await client.post("/decide", json=bad_start)
    assert r1.status_code == 422
    assert r1.json() == {"error": "COMPILATION_FAILED"}

    # Duplicate of failed SESSION_START returns the same 422
    r1_dup = await client.post("/decide", json=bad_start)
    assert r1_dup.status_code == 422
    assert r1_dup.json() == {"error": "COMPILATION_FAILED"}

    # Subsequent event works using default decision
    r2 = await client.post("/decide", json=make_transfer("S-422", seq=2, amount=1000))
    assert r2.status_code == 200
    assert r2.json()["decision"] == "APPROVE"
    assert r2.json()["balance_after"] == 99000

    # Valid RULES_UPDATE replaces rules
    r3 = await client.post("/decide", json={
        "session_id": "S-422", "seq": 3, "type": "RULES_UPDATE",
        "ts": "2026-12-10T22:06:00+06:00", "received_at": "2026-12-10T22:06:00+06:00",
        "rules": {
            "version": "R-2",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{
                "id": "R-BIG", "priority": 10, "enabled": True,
                "text": "If the amount is 5000 Taka or more, decline it as mule activity, and don't check any further rules.",
            }],
        },
    })
    assert r3.status_code == 200 and r3.json()["decision"] == "ACK"

    # Failed RULES_UPDATE -> 422, previous ruleset stays in force!
    bad_upd = {
        "session_id": "S-422", "seq": 4, "type": "RULES_UPDATE",
        "ts": "2026-12-10T22:07:00+06:00", "received_at": "2026-12-10T22:07:00+06:00",
        "rules": {
            "version": "R-3",
            "default": {"decision": "APPROVE", "reason": "NONE"},
            "rules": [{"id": "R-X", "priority": 1, "enabled": True, "text": "invalid nonsense"}],
        },
    }
    r4 = await client.post("/decide", json=bad_upd)
    assert r4.status_code == 422 and r4.json() == {"error": "COMPILATION_FAILED"}

    # Duplicate of failed RULES_UPDATE gets 422
    r4_dup = await client.post("/decide", json=bad_upd)
    assert r4_dup.status_code == 422 and r4_dup.json() == {"error": "COMPILATION_FAILED"}

    # R-BIG from R-2 is STILL in force!
    r5 = await client.post("/decide", json=make_transfer("S-422", seq=5, ts="2026-12-10T22:08:00+06:00", amount=6000))
    assert r5.status_code == 200
    assert r5.json()["decision"] == "DECLINE"
    assert r5.json()["matched_rules"] == ["R-BIG"]


def test_parse_all_49_features_and_deep_nesting() -> None:
    cases = [
        ("If the number of different MFS agents among earlier MFS cash-outs of the same account in the 90 minutes before this event (the current event also counts) is 3 or more, hold it as mule activity, and keep checking the rest.", "f.agents_90m", "gte", 3),
        ("If the number of earlier bill payments of the same account in the 20 minutes before this event is 2 or more, hold it as account takeover, and keep checking the rest.", "f.bills_20m", "gte", 2),
        ("If the number of earlier card payments of the same card in the 5 minutes before this event is 4 or more, decline it as card testing, and don't check any further rules.", "f.card_cnt_5m", "gte", 4),
        ("If the number of earlier card payments of the same card in the 10 minutes before this event is 5 or more, decline it as card testing, and don't check any further rules.", "f.card_count_10m", "gte", 5),
        ("If the number of earlier card payments of the same card in the 15 minutes before this event is 6 or more, decline it as card testing, and don't check any further rules.", "f.card_txn_15m", "gte", 6),
        ("If the number of earlier card payments of the same card in the 30 minutes before this event is 7 or more, decline it as card testing, and don't check any further rules.", "f.card_30m", "gte", 7),
        ("If the largest amount among earlier card payments of the same card in the 30 minutes before this event is 100 Taka or less, hold it as card testing, and keep checking the rest.", "f.card_max_30m", "lte", 100),
        ("If the largest amount among earlier card payments of the same card in the 120 minutes before this event (the current event also counts) is 50000 Taka or more, hold it as card testing, and keep checking the rest.", "f.card_max_120m", "gte", 50000),
        ("If the number of earlier MFS cash-outs of the same customer in the 60 minutes before this event is 3 or more, hold it as mule activity, and keep checking the rest.", "f.cash_count_60m", "gte", 3),
        ("If the largest amount among earlier MFS cash-outs of the same account in the 45 minutes before this event is 20000 Taka or more, hold it as mule activity, and keep checking the rest.", "f.cash_max_45m", "gte", 20000),
        ("If the number of earlier MFS cash-outs of the same account in the 10 minutes before this event is 2 or more, hold it as mule activity, and keep checking the rest.", "f.cashouts_10m", "gte", 2),
        ("If the number of different accounts among earlier transfers to the same payee in the 30 minutes before this event (including this transfer) is 3 or more, decline it as mule activity, and don't check any further rules.", "f.cp_senders_30m", "gte", 3),
        ("If the sum of amount over earlier transfers or logins of the same customer in the 60 minutes before this event is 100000 Taka or more, hold it as mule activity, and keep checking the rest.", "f.cust_amt_60m", "gte", 100000),
        ("If the number of earlier logins of the same device whose login failed in the 30 minutes before this event is 3 or more, hold it as account takeover, and keep checking the rest.", "f.dev_fail_30m", "gte", 3),
        ("If the number of different customers among earlier logins or transfers of the same device in the 60 minutes before this event is 2 or more, hold it as mule activity, and keep checking the rest.", "f.dev_people_60m", "gte", 2),
        ("If the number of different devices among earlier logins of the same customer in the 60 minutes before this event is 3 or more, hold it as account takeover, and keep checking the rest.", "f.devices_60m", "gte", 3),
        ("If the customer failed to log in 2 or more times in the 25 minutes before this event, hold it as account takeover, and keep checking the rest.", "f.failed_25m", "gte", 2),
        ("If the customer failed to log in 3 or more times in the 20 minutes before this event, hold it as account takeover, and keep checking the rest.", "f.failed_logins_20m", "gte", 3),
        ("If the customer failed to log in 3 or more times in the 30 minutes before this event, hold it as account takeover, and keep checking the rest.", "f.failed_logins_30m", "gte", 3),
        ("If the customer failed to log in 3 or more times in the 60 minutes before this event, hold it as account takeover, and keep checking the rest.", "f.failed_logins_60m", "gte", 3),
        ('If the memo of the latest earlier transfer of the same account contains any of these, ignoring case: "urgent", hold it as social engineering scam, and keep checking the rest.', "f.last_memo", "contains_any", ["urgent"]),
        ('If the memo of the latest earlier transfer or MFS cash-out of the same account contains any of these, ignoring case: "cash", hold it as social engineering scam, and keep checking the rest.', "f.last_out_memo", "contains_any", ["cash"]),
        ('If the reset method of the latest earlier password reset of the same customer is equal to "CALL_CENTER", hold it as account takeover, and keep checking the rest.', "f.last_reset_method", "eq", "CALL_CENTER"),
        ("If whole minutes since the customer's latest earlier device change is 30 or less, hold it as account takeover, and keep checking the rest.", "f.mins_since_device_change", "lte", 30),
        ("If whole minutes since the customer's latest earlier failed login is 10 or less, hold it as account takeover, and keep checking the rest.", "f.mins_since_fail", "lte", 10),
        ("If whole minutes since the customer's latest earlier successful login is 5 or less, hold it as account takeover, and keep checking the rest.", "f.mins_since_login", "lte", 5),
        ("If whole minutes since the account's latest earlier outgoing payment (transfers, MFS cash-outs, card payments or bill payments) is 2 or less, hold it as mule activity, and keep checking the rest.", "f.mins_since_out", "lte", 2),
        ("If whole minutes since the customer's latest earlier password reset is 45 or less, hold it as account takeover, and keep checking the rest.", "f.mins_since_reset", "lte", 45),
        ('If the new device of the latest earlier device change of the same customer is equal to "D-9", hold it as account takeover, and keep checking the rest.', "f.new_device", "eq", "D-9"),
        ("If the account has made 5 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 60 minutes before this one, hold it as mule activity, and keep checking the rest.", "f.out_cnt_60m", "gte", 5),
        ("If the account has made 2 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 15 minutes before this one, hold it as mule activity, and keep checking the rest.", "f.out_count_15m", "gte", 2),
        ("If the account has made 2 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 20 minutes before this one, hold it as mule activity, and keep checking the rest.", "f.out_count_20m", "gte", 2),
        ("If the account has made 2 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 25 minutes before this one, hold it as mule activity, and keep checking the rest.", "f.out_count_25m", "gte", 2),
        ("If the account has made 2 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 30 minutes before this one, hold it as mule activity, and keep checking the rest.", "f.out_count_30m", "gte", 2),
        ("If the total amount of earlier transfers of the same account to payees they have never paid before in the 90 minutes before this event is 100000 Taka or more, hold it as mule activity, and keep checking the rest.", "f.out_new_sum_90m", "gte", 100000),
        ("If the sum of amount over earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 30 minutes before this event (including this one) is 80000 Taka or more, hold it as mule activity, and keep checking the rest.", "f.out_sum_30m_inc", "gte", 80000),
        ("If the sum of amount over earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 30 minutes before this event (the current event does not count) is 80000 Taka or more, hold it as mule activity, and keep checking the rest.", "f.out_sum_30m", "gte", 80000),
        ("If the total amount of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 15 minutes before this event is 50000 Taka or more, hold it as mule activity, and keep checking the rest.", "f.out_sum_15m", "gte", 50000),
        ("If the total amount of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 60 minutes before this event is 50000 Taka or more, hold it as mule activity, and keep checking the rest.", "f.out_sum_60m", "gte", 50000),
        ("If the total amount of earlier outgoing payments (transfers, MFS cash-outs, card payments or bill payments) of the same account in the 90 minutes before this event is 50000 Taka or more, hold it as mule activity, and keep checking the rest.", "f.out_sum_90m", "gte", 50000),
        ("If the number of different accounts among earlier transfers to the same payee in the 60 minutes before this event (the current event does not count) is 3 or more, hold it as mule activity, and keep checking the rest.", "f.payers_60m", "gte", 3),
        ("If the number of different accounts among earlier transfers to the same payee in the 60 minutes before this event (the current event also counts) is 3 or more, hold it as mule activity, and keep checking the rest.", "f.senders_to_cp_60m", "gte", 3),
        ("If the number of different accounts among earlier transfers to the same payee in the 15 minutes before this event (the current event also counts) is 2 or more, hold it as mule activity, and keep checking the rest.", "f.senders_15m", "gte", 2),
        ("If the largest amount among earlier transfers of the same account in the 60 minutes before this event is 40000 Taka or more, hold it as mule activity, and keep checking the rest.", "f.tr_max_60m", "gte", 40000),
    ]
    for text, exp_fact, exp_op, exp_val in cases:
        when, _, _ = parse_english_rule(text)
        assert when == {"fact": exp_fact, "op": exp_op, "value": exp_val}, f"Failed for {exp_fact}: got {when}"

    # Deep 4-level nesting + negative number + is_missing
    deep_text = (
        "Decline it as dormant reactivation when both the customer was last active 180 days ago or more "
        "and either the available balance is more than -5 or it is not the case that both "
        "the memo is missing or null and the amount is less than 1000 Taka. "
        "Once that matches, don't check any further rules."
    )
    deep_when, deep_out, deep_stop = parse_english_rule(deep_text)
    assert deep_when == {
        "all": [
            {"fact": "event.customer.last_active_days", "op": "gte", "value": 180},
            {
                "any": [
                    {"fact": "account.balance", "op": "gt", "value": -5},
                    {
                        "not": {
                            "all": [
                                {"fact": "event.memo", "op": "is_missing", "value": None},
                                {"fact": "event.amount", "op": "lt", "value": 1000},
                            ]
                        }
                    },
                ]
            },
        ]
    }
    assert deep_out.decision == "DECLINE"
    assert deep_out.reason == "DORMANT_REACTIVATION"
    assert deep_out.freeze is False
    assert deep_stop is True
