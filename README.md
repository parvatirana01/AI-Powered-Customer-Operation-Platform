# AI-Powered Customer Operations & Intelligence Platform

## Problem Statement

Customer operations teams juggle support tickets, billing inquiries, account issues, and recurring escalations across disconnected tools. Manually triaging requests, spotting trends, and checking service health slows response times and obscures root causes. This platform aims to provide a reliable, testable foundation for automating customer operations workflows and turning operational signals into actionable intelligence.

## Current Milestone: Milestone 5 — Persistence (SQLAlchemy & Alembic)

Milestone 1 established the project skeleton, health helper, and Git setup. Milestone 2 added validated domain models. Milestone 3 added fault-tolerant CSV/JSON ingestion. Milestone 4 added the deterministic health scoring engine and portfolio summary CLI. Milestone 5 adds relational persistence with SQLAlchemy 2.0, Alembic migrations, and idempotent repositories:

- `app/db/config.py`: reads `DATABASE_URL` from the environment (default `sqlite:///./data/customer_ops.db`)
- `app/db/session.py`: engine factory enabling `PRAGMA foreign_keys=ON` for every SQLite connection
- `app/db/models.py`: SQLAlchemy 2.0 `DeclarativeBase` schema for all 6 tables using `Numeric` (never `Float`)
- `app/db/repositories.py`: ORM ↔ domain mappers with UTC normalization (`_as_utc`), idempotent `save_health_report`, chronological `list_health_history`, and idempotent `seed_from_csv`
- `migrations/`: Alembic environment (`render_as_batch=True`, dynamic `DATABASE_URL`) and initial schema migration
- `tests/test_db_schema.py` & `tests/test_db_repositories.py`: constraint, round-trip, idempotency, and Alembic upgrade/downgrade/upgrade tests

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
