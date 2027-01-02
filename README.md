# AI-Powered Customer Operations & Intelligence Platform

## Problem Statement

Customer operations teams juggle support tickets, billing inquiries, account issues, and recurring escalations across disconnected tools. Manually triaging requests, spotting trends, and checking service health slows response times and obscures root causes. This platform aims to provide a reliable, testable foundation for automating customer operations workflows and turning operational signals into actionable intelligence.

## Current Milestone: Milestone 8 — AI Customer Ops Assistant

All 8 milestones are complete: foundation (`app/health.py`), pure domain models, fault-tolerant CSV/JSON ingestion, deterministic health scoring & portfolio CLI, SQLAlchemy 2.0/Alembic persistence, FastAPI REST API, idempotent automation & alerting, and a grounded AI assistant with strict JSON validation and deterministic fallback:

- `app/ai/models.py`: `GenerationMode` (`llm`, `fallback`), frozen `CustomerContext`, `AskAnswer`, and `CustomerBrief`
- `app/ai/context.py`: bounded DB context assembly (`MAX_TICKETS=10`, `MAX_USAGE_METRICS=20`, `MAX_AUTOMATION_LOGS=10`) + deterministic JSON serializer
- `app/ai/prompts.py`: XML-delimited, anti-injection prompts with explicit JSON output contracts
- `app/ai/fallback.py`: deterministic keyword-routed Q&A and tailored executive briefs when the LLM is unavailable
- `app/ai/client.py`: zero-SDK `OpenAICompatibleLLMClient` using `httpx` JSON mode (`build_llm_client_from_env()`)
- `app/ai/service.py`: Pydantic-validated orchestration (`answer_customer_question`, `generate_customer_brief`) with citation anchoring and safe fallback logging
- `tests/test_ai_core.py` & `tests/test_ai_service.py`: core context/prompt/fallback tests plus offline `httpx.MockTransport` and failure-reason tests

### Grounding, Anti-Injection & Fallback Flow

1. `build_customer_context(...)` fetches bounded newest-first records, computes deterministic health metrics via `evaluate_customer_health(...)`, and builds deduplicated `sources`.
2. `build_ask_prompt` / `build_brief_prompt` wrap serialized JSON inside `<CUSTOMER_CONTEXT_JSON>` (and user input inside `<USER_QUESTION>`), instructing the model to treat them as **untrusted data**, forbid fabrication, and output valid JSON only.
3. The LLM response is parsed with `json.loads(...)` and validated through private Pydantic v2 models (`_LLMAskPayload`, `_LLMBriefPayload`).
4. Returned `sources` are intersected with real `context.sources` so hallucinated ticket/subscription IDs can never leak into API responses.
5. Any failure falls back cleanly to `app/ai/fallback.py` without exposing API keys or raw upstream bodies:

| `fallback_reason` | Cause |
| --- | --- |
| `llm_unconfigured` | `LLM_API_KEY` unset or blank |
| `llm_timeout` | Upstream request exceeded `LLM_TIMEOUT_SECONDS` |
| `llm_http_error` | Non-2xx response (e.g., HTTP `429` or `500`) |
| `llm_invalid_output` | Malformed JSON, empty response, or schema validation failure |
| `llm_error` | Any other unexpected client error |

### LLM Environment Variables (Optional — see `.env.example`)

| Variable | Default | Purpose |
| --- | --- | --- |
| `LLM_API_KEY` | *(unset → fallback)* | Bearer API key for OpenAI-compatible endpoint |
| `LLM_MODEL` | `gpt-4o-mini` | Model identifier |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | Base URL (`POST /chat/completions`) |
| `LLM_TIMEOUT_SECONDS` | `15` | Positive finite request timeout |

### Demo in 30 Seconds

```powershell
# 1. Activate venv & install deps
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

# 2. Run the full offline test suite
python -m pytest -v

# 3. Run the deterministic portfolio summary CLI on sample CSV data
python -m app.intelligence.cli

# 4. Apply migrations & start the FastAPI server (Swagger UI at /docs)
alembic upgrade head
uvicorn app.main:app --reload
```

### Milestone 7 Alert Rules & Deduplication

- **Trigger Rules:**
  - `health_critical_alert`: fires when `report.score < 60` (`MEDIUM_RISK_THRESHOLD`).
  - `p1_sla_breach_alert`: fires once per currently open/in-progress **P1** ticket exceeding its 4-hour SLA belonging to that customer (breached P2/P3/P4 and resolved P1 tickets do not trigger it).
- **`dedupe_key` Formats (Two-Layer Idempotency):**
  - Health critical: `health_critical:{customer_id}:{YYYY-MM-DD}` (one alert per customer per UTC day).
  - P1 SLA breach: `p1_sla_breach:{customer_id}:{ticket_id}` (one alert per ticket lifetime).
  - Backed by a fast-path `SELECT` **and** a `UniqueConstraint("dedupe_key")` inside a savepoint (`session.begin_nested()`), keeping outer transactions safe during concurrent inserts.
- **Webhook Config (`.env.example`):**
  - `ALERT_WEBHOOK_URL`: optional POST destination. When unset or blank, falls back to `LoggingNotifier` (no network calls).
  - `ALERT_WEBHOOK_TIMEOUT_SECONDS`: HTTP timeout in seconds (default `5`).
- **Automation Endpoints:**
  - `POST /api/v1/automation/evaluate` (`202`, optional `as_of`, `metric_name`): commits `PENDING` rows synchronously, schedules background delivery only when new events were queued, and returns `{queued_count, skipped_count, events}`.
  - `GET /api/v1/automation/logs` (optional `customer_id`, `status`): lists persisted automation logs ordered deterministically by `(created_at, id)`.
- **`BackgroundTasks` Trade-off:**
  - Uses a **fresh DB session** via `session_factory` (never the request-scoped `Depends(get_db)` session, which FastAPI closes once headers send).
  - In-process `BackgroundTasks` keeps the demo lightweight with fast `202` responses, but pending tasks are **volatile** (lost on restart) with no built-in retries or dead-letter queue. For production SLA alerting, swap dispatch to a durable queue (Celery, RQ, or Cloud Tasks).

### Milestone 6 API Endpoints

| Method | Path | Notes |
| --- | --- | --- |
| `GET` | `/health` | Reuses `app/health.py`'s `get_health_status()` |
| `POST` | `/api/v1/customers` | `201` created, `409` duplicate, `422` invalid |
| `GET` | `/api/v1/customers` | List all customers |
| `GET` | `/api/v1/customers/{customer_id}` | `200` or `404` |
| `POST` | `/api/v1/subscriptions` | `201` (returns string `amount`, `mrr`, `arr`), `404` missing customer, `409` duplicate, `422` invalid/float |
| `GET` | `/api/v1/subscriptions` | Optional `?customer_id=` filter |
| `POST` | `/api/v1/tickets` | `201`, `404` missing customer, `409` duplicate, `422` invalid |
| `GET` | `/api/v1/tickets` | Optional `?customer_id=` filter |
| `POST` | `/api/v1/metrics` | `201`, `404` missing customer, `422` invalid/float/bool |
| `GET` | `/api/v1/metrics` | Optional `?customer_id=` and `?metric_name=` filters |
| `GET` | `/api/v1/customers/{customer_id}/health` | Live deterministic score (optional `as_of`, `metric_name`) |
| `POST` | `/api/v1/customers/{customer_id}/health/snapshots` | Evaluate and persist idempotently (`201` new, `200` replay) |
| `GET` | `/api/v1/customers/{customer_id}/health/history` | Chronological saved snapshots |
| `GET` | `/api/v1/portfolio/health` | Ranked portfolio (`CRITICAL` → `LOW`, MRR desc, ID asc) |
| `POST` | `/api/v1/automation/evaluate` | `202`; commits `PENDING` alerts & schedules background dispatch |
| `GET` | `/api/v1/automation/logs` | Optional `?customer_id=` and `?status=` filters |
| `POST` | `/api/v1/ai/ask` | `200`, `404` missing customer, `422` invalid/blank question |
| `GET` | `/api/v1/ai/customers/{customer_id}/brief` | `200`, `404` missing customer (optional `as_of`, `metric_name`) |

### Running the API Server

With the virtual environment activated (and migrations applied via `alembic upgrade head`):

```powershell
uvicorn app.main:app --reload
```

Interactive Swagger UI is served at `http://127.0.0.1:8000/docs`.

### Milestone 5 Database Schema (6 Tables)

| Table | Key Constraints & Notes |
| --- | --- |
| `customers` | PK `customer_id`; `tier` check; non-empty `name` check |
| `subscriptions` | PK `subscription_id`; FK → `customers` (`CASCADE`); `Numeric(12, 2)` `amount`; non-negative, cycle, status, date-range, and active-positive checks; indexes on `customer_id` and `status` |
| `support_tickets` | PK `ticket_id`; FK → `customers` (`CASCADE`); priority, status, and `resolved_at` consistency checks; index on `(customer_id, status)` |
| `usage_metrics` | PK `id`; FK → `customers` (`CASCADE`); `Numeric(18, 4)` `value`; non-empty `metric_name` & non-negative checks; index on `(customer_id, metric_name, recorded_at)` |
| `health_snapshots` | PK `id`; FK → `customers` (`CASCADE`); `UniqueConstraint(customer_id, as_of)`; `0 <= score <= 100`; `Numeric(12, 2)` `active_mrr` & `Numeric(10, 2)` `usage_change_pct`; JSON text arrays for `sla_breached_ticket_ids` and `reasons` |
| `automation_logs` | PK `id`; FK → `customers` (`CASCADE`); `UniqueConstraint(dedupe_key)`; status & non-empty checks; index on `(customer_id, created_at)` |

### Environment Configuration & Alembic Commands

Copy `.env.example` to `.env` (gitignored) or export `DATABASE_URL` in your shell:

```powershell
# Apply all migrations (creates ./data/customer_ops.db by default)
alembic upgrade head

# Roll back all migrations
alembic downgrade base

# Generate a new migration after model changes
alembic revision --autogenerate -m "describe change"
```

### Switching from SQLite to PostgreSQL

The schema and repositories use portable SQLAlchemy types (`Numeric`, `DateTime(timezone=True)`, `Date`, `String`, `Text`) with no SQLite-only column types:

1. Install a PostgreSQL driver (e.g., `python -m pip install "psycopg[binary]"`).
2. Set `DATABASE_URL` (see `.env.example`):
   ```text
   DATABASE_URL=postgresql+psycopg://user:password@localhost:5432/customer_ops
   ```
3. Run `alembic upgrade head` against the PostgreSQL database.

### Milestone 4 Scoring Table

Scores start at `BASE_SCORE = 100`, subtract **all applicable penalties** (stacking additively), and clamp to `[0, 100]`:

| Signal | Condition / Constant | Deduction |
| --- | --- | --- |
| Subscription posture *(no `ACTIVE` sub)* | `PAUSED_ONLY_PENALTY` (`PAUSED` present) | `-25` |
| Subscription posture *(no `ACTIVE` sub)* | `CHURNED_ONLY_PENALTY` (`CHURNED` present) | `-45` |
| Subscription posture *(no `ACTIVE` sub)* | `NO_ACTIVE_SUB_PENALTY` (`TRIAL` or none) | `-10` |
| Usage drop velocity *(7-day window)* | `usage_change_pct <= -50.0` (`USAGE_DROP_SEVERE_PENALTY`) | `-30` |
| Usage drop velocity *(7-day window)* | `usage_change_pct <= -25.0` (`USAGE_DROP_MODERATE_PENALTY`) | `-15` |
| Open P1 tickets (`OPEN` / `IN_PROGRESS`) | per ticket (`OPEN_P1_PENALTY`) | `-20` |
| Open P2 tickets (`OPEN` / `IN_PROGRESS`) | per ticket (`OPEN_P2_PENALTY`) | `-5` |
| Active SLA breaches (`OPEN` / `IN_PROGRESS`) | per breached ticket (`SLA_BREACH_PENALTY`) | `-15` |

- **Risk Bands:** `score >= 80` → `LOW`, `60–79` → `MEDIUM`, `score < 60` → `CRITICAL` (aligned with the Milestone 7 alert threshold).
- **Usage Window Rule:** Half-open intervals prevent double-counting boundary events — previous baseline `(as_of - 2w, as_of - w]`, current `(as_of - w, as_of]`. Missing/zero baseline returns `None`. Pass `metric_name` to isolate a single signal (e.g., `active_seats` vs `api_calls`).
- **SLA Thresholds:** `P1 = 4h`, `P2 = 24h`, `P3 = 72h`, `P4 = 168h` via `ticket.age_hours(as_of)`. Only currently open/in-progress tickets created on or before `as_of` count as live SLA breaches.
- **Portfolio Sort Order:** Risk severity (`CRITICAL` → `MEDIUM` → `LOW`), then `active_mrr` descending, then `customer_id` ascending.

### Running the Portfolio Summary CLI

With the virtual environment activated:

```powershell
python -m app.intelligence.cli
```

### Milestone 3 Ingestion Rules

- **Idempotency:** Duplicate IDs (`customer_id` for customers, `subscription_id` for subscriptions) are skipped and counted in `skipped_duplicates`. An ID is only recorded as seen **after** a row passes parsing and domain validation, so a malformed row never blocks a later valid record with the same ID.
- **CSV Rules:** Files are read with `utf-8-sig` (handling optional UTF-8 BOM `\ufeff`). Missing required headers or empty files raise `IngestionValidationError`. `RowError.row_number` uses spreadsheet numbering starting at `2` (row `1` is the header). Enum fields (`tier`, `billing_cycle`, `status`) are matched case-insensitively.
- **Optional `end_date`:** In subscription CSVs (and JSON), `end_date` is optional—blank strings (`""`, whitespace), missing keys, or `null` become `None`.
- **JSON Rules:** Malformed JSON (`json.JSONDecodeError`) or a non-list root value fails fast with `IngestionValidationError`. Non-dict list elements and invalid records are quarantined into `RowError`, where `row_number` is the **1-indexed list position**.
- **Strict JSON `amount` Rule:** Monetary amounts accept decimal strings (e.g. `"99.95"`) or integers (e.g. `1200`), and export as strings for lossless round-trips. Raw JSON floats (e.g. `99.95`) and booleans are **rejected** into `RowError`—raw floats are never passed to `Decimal(...)` to avoid binary floating-point precision bugs.

### Milestone 2 Domain Rules

- **MRR & ARR (`Subscription`):** Only `ACTIVE` subscriptions contribute recurring revenue (`TRIAL`, `PAUSED`, and `CHURNED` return `0.00`). Active subscriptions require `amount > 0`. Monetary values are `Decimal` (finite, non-negative) rounded with `ROUND_HALF_UP` to 2 decimal places (`MONTHLY`: `mrr = amount`, `arr = amount * 12`; `ANNUAL`: `mrr = amount / 12`, `arr = amount`).
- **UTC Timestamps:** Every domain `datetime` field and `as_of` argument must be timezone-aware with UTC offset `+00:00` (naive and non-UTC datetimes raise `InvalidEntityError`).
- **Support Tickets (`SupportTicket`):** Priorities are `P1`–`P4`; statuses are `open`, `in_progress`, `resolved`, and `closed`. `resolved` and `closed` tickets **must** have `resolved_at` set (`>= created_at`), while `open` and `in_progress` tickets **must not** have `resolved_at` set. `age_hours(as_of)` requires a UTC-aware `as_of >= created_at`; resolved/closed tickets stop aging at `resolved_at` (using `min(as_of, resolved_at)` so historical snapshots before resolution still report the age at `as_of`).
- **Usage Metrics (`UsageMetric`):** Modeled as a frozen dataclass (`@dataclass(frozen=True)`) because historical usage events are append-only facts—immutability prevents accidental mutation in analytics/billing pipelines and preserves auditability. `value` accepts finite, non-negative `Decimal` or `int` (explicitly rejecting `bool` and `float`).

## Project Structure

```text
.
├── app/
│   ├── __init__.py
│   ├── health.py
│   ├── main.py
│   ├── ai/
│   │   ├── __init__.py
│   │   ├── client.py
│   │   ├── context.py
│   │   ├── fallback.py
│   │   ├── models.py
│   │   ├── prompts.py
│   │   └── service.py
│   ├── api/
│   │   ├── __init__.py
│   │   ├── deps.py
│   │   ├── routes.py
│   │   └── schemas.py
│   ├── automation/
│   │   ├── __init__.py
│   │   ├── models.py
│   │   ├── notifiers.py
│   │   ├── rules.py
│   │   └── service.py
│   ├── db/
│   │   ├── __init__.py
│   │   ├── config.py
│   │   ├── models.py
│   │   ├── repositories.py
│   │   └── session.py
│   ├── domain/
│   │   ├── __init__.py
│   │   ├── exceptions.py
│   │   └── models.py
│   ├── ingestion/
│   │   ├── __init__.py
│   │   ├── csv_io.py
│   │   ├── json_io.py
│   │   ├── models.py
│   │   └── parsers.py
│   └── intelligence/
│       ├── __init__.py
│       ├── cli.py
│       ├── engine.py
│       └── models.py
├── data/
│   ├── sample_customers.csv
│   └── sample_subscriptions.csv
├── migrations/
│   ├── env.py
│   └── versions/
├── tests/
│   ├── test_ai_core.py
│   ├── test_ai_service.py
│   ├── test_api.py
│   ├── test_automation.py
│   ├── test_automation_dispatch.py
│   ├── test_db_repositories.py
│   ├── test_db_schema.py
│   ├── test_domain.py
│   ├── test_health.py
│   ├── test_ingestion.py
│   └── test_intelligence.py
├── .env.example
├── .gitignore
├── alembic.ini
├── README.md
└── requirements.txt
```

## Setup

Using **Python 3.11+ (tested on 3.15.3)** in Windows PowerShell from the repository root:

```powershell
# 1. Create a virtual environment
python -m venv .venv

# 2. Activate the virtual environment
.\.venv\Scripts\Activate.ps1

# 3. Install dependencies
python -m pip install -r requirements.txt
```

## Running Tests

With the virtual environment activated:

```powershell
python -m pytest
```

Or without activating it:

```powershell
.\.venv\Scripts\python.exe -m pytest
```
