# Explanation Video Script — BYTE CITY: NIGHT WATCH
**Target Duration:** ~2.5 to 3 minutes

---

### 1. The Problem (0:00 – 0:25)
> "Hi everyone! We built **Night Watch** for RUET CSE Fest 2K27 Mission 01.
> The challenge is to run Byte City Bank's real-time fraud rule engine during peak night traffic.
> Four things make this hard: fraud rules arrive in natural spoken English and get replaced live mid-night; balances and holds are real under concurrent rush-hour traffic; network delivery is messy — events arrive out of order, duplicated, or dropped; and every mistake costs real Taka."

### 2. Our Solution (0:25 – 0:45)
> "Our solution is a fast, deterministic FastAPI backend in Python with **zero external LLM calls at runtime**.
> Every transaction is processed in microseconds with exact rule-language semantics, strict ledger integrity, and per-session asynchronous ordering — ready to run reliably on a single free-tier HTTPS instance for the entire 48-hour evaluation window."

### 3. System Architecture (0:45 – 1:10)
> *(Show folder structure `app/`)*
> "We structured the backend cleanly into focused modules:
> - `validation.py` enforces strict request schemas and returns exact `400` error codes without mutating session state.
> - `session_manager.py` and `event_ordering.py` isolate every `session_id` with its own `asyncio.Lock`, sequence buffer, `1500ms` gap timer, and idempotency store.
> - `rule_parser.py`, `rule_compiler.py`, and `rule_engine.py` compile English rules into structured ASTs and evaluate them deterministically.
> - `features.py`, `facts.py`, `banking.py`, `ledger.py`, and `analyst.py` compute all 49 historical features, all 8 built-in facts, and execute the exact 7-step banking pipeline."

### 4. English Rule Compilation (1:10 – 1:40)
> *(Show `app/rule_parser.py` and Night 0 `R-ATO-02` example)*
> "Instead of calling an external AI API that could be slow or non-deterministic, we built a multi-stage deterministic compiler tailored to the risk desk's conventions:
> 1. **Quote masking** preserves exact Unicode, Bangla, case, and spacing in open strings.
> 2. **Outcome & stop extraction** handles both condition-first and outcome-first rules.
> 3. **Phrase protection & list extraction** shields boundaries like `or more` and parenthetical payment lists before parsing boolean groups.
> 4. A **recursive-descent parser** handles nested `all`, `any`, `not`, `both...and`, `either...or`, empty groups, and unknown facts cleanly."

### 5. Transaction Processing & Messy Delivery (1:40 – 2:05)
> "When an out-of-order wave like `[4, 3]` arrives, `seq=4` buffers asynchronously until `seq=3` arrives, then both drain in exact `seq` order. If an event is dropped, the `1500ms` gap timer advances the night and marks late arrivals as `409 STALE_SEQ`. Duplicates always return the exact original stored response, even after a `RULES_UPDATE`.
> For money-out events, we run the exact 7-step pipeline: incoming credits, frozen check, funds check, rule engine with all 49 features, Dhaka-hour hold capacity, freeze actions, and atomic ledger updates."

### 6. Live API Demo & Testing Results (2:05 – 2:35)
> *(Show terminal running `pytest -v` and `python scripts/replay_night0.py`)*
> "Here we run our full automated suite of 26 tests covering validation, all 49 features, 30 simultaneous rush-hour withdrawals, out-of-order waves, analyst verdicts, idempotency, and session isolation — all 26 pass in under a second.
> And replaying the official `Night_Watch_Night_0.json` practice night matches 7 out of 7 deliveries field-for-field, including exact facts, decisions, and balances."

### 7. Deployment (2:35 – 2:55)
> *(Show `GET /health` on the live HTTPS URL)*
> "The API is containerized with a `Dockerfile` and configured with `render.yaml` running a single Uvicorn async worker (`--workers 1`) so in-memory session state stays consistent across concurrent requests. Both `/health` and `/decide` are live and verified over HTTPS. Thank you!"
