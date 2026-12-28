# AI-Powered Customer Operations & Intelligence Platform

## Problem Statement

Customer operations teams juggle support tickets, billing inquiries, account issues, and recurring escalations across disconnected tools. Manually triaging requests, spotting trends, and checking service health slows response times and obscures root causes. This platform aims to provide a reliable, testable foundation for automating customer operations workflows and turning operational signals into actionable intelligence.

## Current Milestone: Milestone 4 — Health Scoring Engine & Portfolio Summary

Milestone 1 established the project skeleton, health helper, test runner, and Git setup. Milestone 2 added validated domain models (`Customer`, `Subscription`, `SupportTicket`, `UsageMetric`). Milestone 3 added fault-tolerant CSV and JSON ingestion backed by shared parsers. Milestone 4 introduces a deterministic customer health scoring engine, portfolio ranking, and a runnable summary CLI:

- `app/intelligence/models.py`: `ChurnRisk` (`LOW`, `MEDIUM`, `CRITICAL`) and frozen `HealthReport`
- `app/intelligence/engine.py`: composable scoring helpers, `evaluate_customer_health`, and `evaluate_portfolio`
- `app/intelligence/cli.py`: runnable summary script (`python -m app.intelligence.cli`) using `data/sample_*.csv`
- `tests/test_intelligence.py`: unit, boundary, isolation, determinism, `metric_name` filtering, portfolio sorting, and CLI smoke tests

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

### Milestone 3 Ingestion Overview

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
├── tests/
│   ├── test_domain.py
│   ├── test_health.py
│   ├── test_ingestion.py
│   └── test_intelligence.py
├── .gitignore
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
