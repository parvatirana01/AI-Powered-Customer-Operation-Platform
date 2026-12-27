# AI-Powered Customer Operations & Intelligence Platform

## Problem Statement

Customer operations teams juggle support tickets, billing inquiries, account issues, and recurring escalations across disconnected tools. Manually triaging requests, spotting trends, and checking service health slows response times and obscures root causes. This platform aims to provide a reliable, testable foundation for automating customer operations workflows and turning operational signals into actionable intelligence.

## Current Milestone: Milestone 1 — Foundation

Milestone 1 sets up a clean, reproducible Python project skeleton before adding API endpoints or AI workflows:

- Package layout (`app/` and `tests/`)
- Minimal health status helper (`app/health.py`) returning a structured status payload
- Automated unit tests (`tests/test_health.py`) verified with `pytest`
- Dependency manifest (`requirements.txt`, UTF-8)
- Repository hygiene (`.gitignore` excluding `.venv/`, `.pytest_cache/`, `__pycache__/`, and `.env`)
- Git initialization and GitHub remote hosting

## Project Structure

```text
.
├── app/
│   ├── __init__.py
│   └── health.py
├── tests/
│   └── test_health.py
├── .gitignore
├── README.md
└── requirements.txt
```

## Setup

Using **Python 3.15+** in Windows PowerShell from the repository root:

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
