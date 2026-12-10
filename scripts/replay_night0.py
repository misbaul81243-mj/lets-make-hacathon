"""Standalone Night 0 replay harness producing a detailed field-level comparison report.

Usage:
  # Replay in-process against the local FastAPI app:
  .venv\\Scripts\\python.exe scripts\\replay_night0.py

  # Replay against a running local or deployed HTTPS server:
  .venv\\Scripts\\python.exe scripts\\replay_night0.py https://your-service.onrender.com
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from app.main import create_app  # noqa: E402
from tests.test_night0 import replay_night0  # noqa: E402


async def main() -> int:
    base_url = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else None

    if base_url:
        async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
            health = await client.get("/health")
            print(f"HEALTH CHECK ({base_url}/health): HTTP {health.status_code} {health.text}")
            results = await replay_night0(client)
    else:
        app = create_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            health = await client.get("/health")
            print(f"HEALTH CHECK (in-process): HTTP {health.status_code} {health.text}")
            results = await replay_night0(client)
        await app.state.session_manager.shutdown()

    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    failed = total - passed

    print("\n================ NIGHT 0 REPLAY REPORT ================")
    print(f"TOTAL TESTS : {total}")
    print(f"PASSED      : {passed}")
    print(f"FAILED      : {failed}")
    print("-------------------------------------------------------")
    for r in results:
        status = "PASS" if r["passed"] else "FAIL"
        print(f"  seq={r['seq']:2d}  {r['type']:15s}  [{status}]")
        for diff in r["diffs"]:
            print(f"      DIFF: {diff}")
    print("=======================================================\n")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
