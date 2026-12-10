# BYTE CITY — NIGHT WATCH
**RUET CSE Fest 2K27 · AI Hackathon (Mission 01)**

A deterministic, real-time fraud rule engine and banking ledger API built with FastAPI and Python `asyncio` for the **Byte City — Night Watch** challenge.

---

## Architecture Overview

```
app/
├── main.py              # FastAPI endpoints: GET /health, POST /decide
├── config.py            # Official enums, Dhaka timezone (+06:00), keyword sets
├── models.py            # Session, ledger, hold, rule, and ordering dataclasses
├── utils.py             # Strict JSON type helpers, Dhaka timestamps, canonical JSON
├── validation.py        # Strict request & schema validation (exact 400 error codes)
├── rule_parser.py       # Deterministic English-to-AST rule parser (§1.7 & §2)
├── rule_compiler.py     # Ruleset compiler with 422 fallback handling (§1.8)
├── rule_engine.py       # Strict deterministic rule evaluator (§1.3–§1.5)
├── features.py          # All 49 published historical features (§1.6 & §2)
├── facts.py             # All 8 built-in facts, 36 event fields, graded fact filtering
├── ledger.py            # Balances, holds, Dhaka-hour hold capacity, account freezes
├── analyst.py           # ANALYST_VERDICT hold resolution & confirmed fraud payees
├── banking.py           # Exact 7-step banking decision pipeline (§10.2)
├── event_processor.py   # Dispatcher for all 15 official event types
├── event_ordering.py    # Per-session seq ordering, gap_timeout_ms, idempotency, 409s
└── session_manager.py   # Isolated multi-session lifecycle manager

scripts/
└── replay_night0.py     # Official Night 0 replay harness (local or live URL)

tests/                   # 26 automated tests across 14 modules
```

### Key Design Highlights
- **Zero External LLM / Paid API Dependencies**: Every English rule is compiled deterministically using quote-masking, phrase protection, recursive-descent boolean grouping, and exact Keyword Table mapping.
- **Exact Rule Language Semantics**: Strict JSON types (`bool != int`), missing-fact false semantics (including `neq` and `not_in`), Unicode NFC case-insensitive `contains_any`, empty groups/lists, priority + code-point `id` tie-breaking, and `stop` handling.
- **Complete Feature & Fact Coverage**: All 49 published historical `f.*` features, all 8 built-in facts, and all 36 `event.*` fields, with historical continuity across `RULES_UPDATE`.
- **Messy Delivery & Concurrency**: Per-session `asyncio.Lock`, out-of-order buffering by `seq` (never `received_at`), configurable `gap_timeout_ms` expiry, exact payload idempotency, `PAYLOAD_MISMATCH`, `STALE_SEQ`, and full cross-session isolation.

---

## Technology Stack

- **Python 3.12+** (tested on Python 3.14)
- **FastAPI** + **Uvicorn** (single async worker for consistent in-memory state)
- **Pydantic**
- **Pytest** + **pytest-asyncio** + **HTTPX**

---

## Local Setup & Run (Windows PowerShell)

```powershell
# 1. Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependencies
pip install -r requirements.txt

# 3. Run the full test suite
pytest -v

# 4. Replay Night 0 (in-process)
python scripts\replay_night0.py

# 5. Start the API server locally
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

Test the running local server:
```powershell
Invoke-RestMethod -Uri http://127.0.0.1:8000/health
python scripts\replay_night0.py http://127.0.0.1:8000
```

---

## API Documentation

### `GET /health`
Returns HTTP `200`:
```json
{"status":"ok"}
```

### `POST /decide`
Accepts any of the 15 official event types (`SESSION_START`, `SESSION_END`, `RULES_UPDATE`, `ANALYST_VERDICT`, `BENEFICIARY_ADD`, `BILL_PAY`, `CARD_TXN`, `DEVICE_CHANGE`, `LOGIN`, `MFS_CASHOUT`, `PASSWORD_RESET`, `REMITTANCE_IN`, `SALARY_CREDIT`, `SIM_SWAP`, `TRANSFER`).

#### Example Request (`TRANSFER`)
```json
{
  "session_id": "S-014",
  "seq": 6,
  "type": "TRANSFER",
  "ts": "2026-12-10T23:20:00+06:00",
  "received_at": "2026-12-10T23:20:03+06:00",
  "customer": {
    "id": "C-113",
    "segment": "SALARIED",
    "age_band": "26-35",
    "avg_monthly_out": 30000,
    "home_geo": "Rajshahi",
    "account_age_days": 1460,
    "last_active_days": 1
  },
  "account_id": "A-113",
  "amount": 15000,
  "rail": "NPSB",
  "device_id": "D-ff02",
  "geo": "Dhaka",
  "counterparty": {
    "account_id": "X-771",
    "bank": "Eastern Bank",
    "name": "Rakib Traders",
    "first_seen": null
  },
  "memo": "invest bonus"
}
```

#### Example Response (`200 OK`)
```json
{
  "decision": "HOLD",
  "reason_codes": ["ACCOUNT_TAKEOVER"],
  "matched_rules": ["R-ATO-03"],
  "actions": [],
  "balance_after": 65000,
  "facts": {
    "f.mins_since_sim_swap": 15,
    "counterparty.is_new": true,
    "f.out_count_10m": 0,
    "f.failed_logins_45m": 2
  },
  "explanation": "HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: f.mins_since_sim_swap=15, counterparty.is_new=true, f.out_count_10m=0, f.failed_logins_45m=2."
}
```

#### Error Responses
- `400 {"error":"MALFORMED_JSON"}`
- `400 {"error":"MISSING_FIELD"}`
- `400 {"error":"INVALID_FIELD"}`
- `400 {"error":"UNKNOWN_TYPE"}`
- `400 {"error":"UNKNOWN_SESSION"}`
- `400 {"error":"UNKNOWN_ACCOUNT"}`
- `409 {"error":"PAYLOAD_MISMATCH"}`
- `409 {"error":"STALE_SEQ"}`
- `422 {"error":"COMPILATION_FAILED"}`

---

## Environment Variables

See `.env.example`:
- `HOST` (default: `0.0.0.0`)
- `PORT` (default: `8000`, automatically injected by Render / Railway / Docker)
- `LOG_LEVEL` (default: `INFO`)

---

## Deployment Instructions (Render — Free HTTPS)

> **Important**: Always run with `--workers 1` so all concurrent requests share the same in-memory session state.

### Option A: Render Blueprint (`render.yaml`)
1. Push this repository to GitHub (keep it private or share per organizer instructions until lock time).
2. Log in to [Render](https://render.com) → **New +** → **Web Service** (or **Blueprint**).
3. Connect your GitHub repository.
4. Confirm settings:
   - **Runtime**: Python 3 (or Docker using `Dockerfile`)
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`
   - **Health Check Path**: `/health`
5. Deploy and verify the public HTTPS URL:
   ```powershell
   Invoke-RestMethod -Uri https://<your-app>.onrender.com/health
   .\.venv\Scripts\python.exe scripts\replay_night0.py https://<your-app>.onrender.com
   ```

### Option B: Docker
```powershell
docker build -t night-watch .
docker run -p 8000:8000 night-watch
```

---

## AI Tools Used

- **Antigravity (Google DeepMind coding assistant)** was used during development for architecture design, deterministic rule-parser engineering, test suite generation, and documentation.
- **At runtime**: Zero external LLM or paid AI API calls are made; all English rule compilation and transaction evaluation are 100% deterministic in-process Python.
