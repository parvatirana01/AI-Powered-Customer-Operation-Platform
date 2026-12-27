# AI-Powered Customer Operations & Intelligence Platform

## Problem Statement

Customer operations teams juggle support tickets, billing inquiries, account issues, and recurring escalations across disconnected tools. Manually triaging requests, spotting trends, and checking service health slows response times and obscures root causes. This platform aims to provide a reliable, testable foundation for automating customer operations workflows and turning operational signals into actionable intelligence.

## Current Milestone: Milestone 2 — Domain Model

Milestone 1 established the project skeleton, health helper, test runner, dependency manifest, and Git setup. Milestone 2 introduces validated, self-contained domain models and tests:

- `app/domain/exceptions.py`: `DomainError`, `InvalidEntityError`, `InvalidSubscriptionError`
- `app/domain/models.py`: `Customer`, `Subscription`, `SupportTicket`, and `UsageMetric` with supporting enums
- `tests/test_domain.py`: parametrized unit tests for happy paths, validation boundaries, revenue calculations, ticket aging, and immutability

### Domain Rules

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
│   └── domain/
│       ├── __init__.py
│       ├── exceptions.py
│       └── models.py
├── tests/
│   ├── test_domain.py
│   └── test_health.py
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
