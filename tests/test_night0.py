"""Automated replay test for the official Night 0 practice file (Night_Watch_Night_0.json)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest

NIGHT_0_PATH = Path(__file__).resolve().parent.parent / "problem_set" / "Night_Watch_Night_0.json"


async def replay_night0(client: httpx.AsyncClient) -> list[dict[str, Any]]:
    """
    Replay Night_Watch_Night_0.json respecting its delivery waves (seq and ooo)
    and return per-delivery comparison results.
    """
    data = json.loads(NIGHT_0_PATH.read_text(encoding="utf-8"))
    deliveries = data["deliveries"]
    waves = data.get("waves", [])

    results: list[dict[str, Any]] = []
    i = 0
    while i < len(deliveries):
        d = deliveries[i]
        if d.get("wave") == "ooo":
            block_idx = d["block"]
            block_deliveries = []
            while i < len(deliveries) and deliveries[i].get("wave") == "ooo" and deliveries[i].get("block") == block_idx:
                block_deliveries.append(deliveries[i])
                i += 1

            # Determine send order from waves[block_idx]["order"]
            order = waves[block_idx]["order"]
            by_seq = {item["event"]["seq"]: item for item in block_deliveries}
            ordered_items = [by_seq[s] for s in order]

            async def _send_staggered(idx: int, item: dict[str, Any]):
                if idx > 0:
                    await asyncio.sleep(0.03 * idx)  # <= 100ms stagger per spec §6.2
                resp = await client.post("/decide", json=item["event"])
                return item, resp

            sent = await asyncio.gather(
                *(_send_staggered(idx, item) for idx, item in enumerate(ordered_items))
            )
            # Re-sort results by delivery seq for deterministic reporting
            for item, resp in sorted(sent, key=lambda pair: pair[0]["event"]["seq"]):
                results.append(_compare_delivery(item, resp))
        else:
            resp = await client.post("/decide", json=d["event"])
            results.append(_compare_delivery(d, resp))
            i += 1

    return results


def _compare_delivery(expected_delivery: dict[str, Any], resp: httpx.Response) -> dict[str, Any]:
    seq = expected_delivery["event"]["seq"]
    ev_type = expected_delivery["event"]["type"]
    exp_status = expected_delivery["status"]
    exp_body = expected_delivery["body"]
    act_body = resp.json()
    diffs: list[str] = []

    if resp.status_code != exp_status:
        diffs.append(f"status: expected {exp_status}, got {resp.status_code}")

    for field in ("decision", "reason_codes", "matched_rules", "actions", "balance_after"):
        if field in exp_body:
            if act_body.get(field) != exp_body[field]:
                diffs.append(f"{field}: expected {exp_body[field]!r}, got {act_body.get(field)!r}")
        elif field == "balance_after" and act_body.get(field) is not None:
            diffs.append(f"balance_after: expected omitted/null, got {act_body.get(field)!r}")

    if "facts" in exp_body:
        act_facts = act_body.get("facts")
        if act_facts != exp_body["facts"]:
            diffs.append(f"facts: expected {exp_body['facts']!r}, got {act_facts!r}")

    if ev_type in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN"):
        if not isinstance(act_body.get("explanation"), str) or not act_body["explanation"].strip():
            diffs.append("explanation: missing or empty on money event")

    return {
        "seq": seq,
        "type": ev_type,
        "passed": len(diffs) == 0,
        "diffs": diffs,
    }


@pytest.mark.asyncio
async def test_night0_full_replay(client: httpx.AsyncClient) -> None:
    results = await replay_night0(client)
    assert len(results) == 7
    failures = [r for r in results if not r["passed"]]
    assert not failures, f"Night 0 mismatches: {failures}"
