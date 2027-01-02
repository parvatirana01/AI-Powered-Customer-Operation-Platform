from collections.abc import Generator

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db, get_llm_client, get_notifier, get_session_factory
from app.automation.models import AutomationEvent
from app.db.models import Base
from app.db.session import create_db_engine
from app.health import get_health_status
from app.main import app


@pytest.fixture()
def client() -> Generator[TestClient, None, None]:
    db_engine = create_db_engine("sqlite:///:memory:", poolclass=StaticPool)
    Base.metadata.create_all(db_engine)

    def override_get_db() -> Generator[Session, None, None]:
        with Session(db_engine) as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        db_engine.dispose()


def _customer_payload(
    customer_id: str = "cus-1",
    name: str = "Acme Corp",
    tier: str = "growth",
    created_at: str = "2026-01-01T10:00:00Z",
) -> dict[str, str]:
    return {
        "customer_id": customer_id,
        "name": name,
        "tier": tier,
        "created_at": created_at,
    }


def _subscription_payload(
    subscription_id: str = "sub-1",
    customer_id: str = "cus-1",
    billing_cycle: str = "monthly",
    amount: str | int | float | bool = "99.95",
    status: str = "active",
    start_date: str = "2026-01-01",
    end_date: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "subscription_id": subscription_id,
        "customer_id": customer_id,
        "billing_cycle": billing_cycle,
        "amount": amount,
        "status": status,
        "start_date": start_date,
    }
    if end_date is not None:
        payload["end_date"] = end_date
    return payload


def test_health_endpoint_matches_health_helper(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == get_health_status()


def test_customer_crud_happy_path_and_errors(client: TestClient) -> None:
    # Missing customer -> 404
    assert client.get("/api/v1/customers/missing").status_code == 404

    # Create -> 201
    created = client.post("/api/v1/customers", json=_customer_payload())
    assert created.status_code == 201
    assert created.json()["customer_id"] == "cus-1"
    assert created.json()["tier"] == "growth"

    # Duplicate -> 409
    duplicate = client.post("/api/v1/customers", json=_customer_payload())
    assert duplicate.status_code == 409

    # Get by ID -> 200
    fetched = client.get("/api/v1/customers/cus-1")
    assert fetched.status_code == 200
    assert fetched.json()["name"] == "Acme Corp"

    # List -> 200
    listed = client.get("/api/v1/customers")
    assert listed.status_code == 200
    assert [c["customer_id"] for c in listed.json()] == ["cus-1"]


@pytest.mark.parametrize(
    "payload",
    [
        _customer_payload(tier="vip"),
        _customer_payload(name="   "),
        _customer_payload(created_at="2026-01-01T10:00:00"),
        _customer_payload(created_at="2026-01-01T10:00:00+05:30"),
    ],
)
def test_create_customer_invalid_returns_422(
    client: TestClient, payload: dict[str, str]
) -> None:
    response = client.post("/api/v1/customers", json=payload)
    assert response.status_code == 422


def test_subscription_crud_computes_mrr_arr_strings_and_filters(
    client: TestClient,
) -> None:
    # Missing customer -> 404
    missing_cus = client.post("/api/v1/subscriptions", json=_subscription_payload())
    assert missing_cus.status_code == 404

    client.post("/api/v1/customers", json=_customer_payload("cus-1"))
    client.post("/api/v1/customers", json=_customer_payload("cus-2", "Beta Inc"))

    # Monthly active subscription -> 201 with string amount/mrr/arr
    monthly = client.post(
        "/api/v1/subscriptions",
        json=_subscription_payload("sub-1", "cus-1", "monthly", "99.95"),
    )
    assert monthly.status_code == 201
    body = monthly.json()
    assert body["amount"] == "99.95"
    assert body["mrr"] == "99.95"
    assert body["arr"] == "1199.40"
    assert isinstance(body["amount"], str)
    assert isinstance(body["mrr"], str)
    assert isinstance(body["arr"], str)

    # Duplicate subscription -> 409
    dup = client.post(
        "/api/v1/subscriptions",
        json=_subscription_payload("sub-1", "cus-1", "monthly", "99.95"),
    )
    assert dup.status_code == 409

    # Annual subscription for second customer
    annual = client.post(
        "/api/v1/subscriptions",
        json=_subscription_payload("sub-2", "cus-2", "annual", "1200.00"),
    )
    assert annual.status_code == 201
    assert annual.json()["mrr"] == "100.00"
    assert annual.json()["arr"] == "1200.00"

    # List all vs filtered by ?customer_id=
    all_subs = client.get("/api/v1/subscriptions")
    assert all_subs.status_code == 200
    assert [s["subscription_id"] for s in all_subs.json()] == ["sub-1", "sub-2"]

    cus_2_subs = client.get("/api/v1/subscriptions?customer_id=cus-2")
    assert cus_2_subs.status_code == 200
    assert [s["subscription_id"] for s in cus_2_subs.json()] == ["sub-2"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"amount": 99.95},
        {"amount": True},
        {"amount": "-10.00"},
        {"amount": "0.00"},
        {"end_date": "2025-12-31"},
    ],
)
def test_create_subscription_invalid_returns_422(
    client: TestClient, overrides: dict[str, object]
) -> None:
    client.post("/api/v1/customers", json=_customer_payload())
    payload = _subscription_payload(**overrides)  # type: ignore[arg-type]
    response = client.post("/api/v1/subscriptions", json=payload)
    assert response.status_code == 422


def _ticket_payload(
    ticket_id: str = "tkt-1",
    customer_id: str = "cus-1",
    priority: str = "P1",
    status: str = "open",
    created_at: str = "2026-04-15T06:00:00Z",
    resolved_at: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "ticket_id": ticket_id,
        "customer_id": customer_id,
        "priority": priority,
        "status": status,
        "created_at": created_at,
    }
    if resolved_at is not None:
        payload["resolved_at"] = resolved_at
    return payload


def test_ticket_crud_and_error_cases(client: TestClient) -> None:
    # Missing customer -> 404
    assert client.post("/api/v1/tickets", json=_ticket_payload()).status_code == 404

    client.post("/api/v1/customers", json=_customer_payload("cus-1"))
    client.post("/api/v1/customers", json=_customer_payload("cus-2", "Beta"))

    # Create open P1 -> 201
    created = client.post("/api/v1/tickets", json=_ticket_payload())
    assert created.status_code == 201
    assert created.json()["ticket_id"] == "tkt-1"

    # Duplicate -> 409
    assert client.post("/api/v1/tickets", json=_ticket_payload()).status_code == 409

    # Create resolved ticket for cus-2
    resolved = client.post(
        "/api/v1/tickets",
        json=_ticket_payload(
            "tkt-2",
            "cus-2",
            priority="P2",
            status="resolved",
            created_at="2026-04-15T04:00:00Z",
            resolved_at="2026-04-15T06:00:00Z",
        ),
    )
    assert resolved.status_code == 201

    # Filter by ?customer_id=
    cus_2_tickets = client.get("/api/v1/tickets?customer_id=cus-2")
    assert cus_2_tickets.status_code == 200
    assert [t["ticket_id"] for t in cus_2_tickets.json()] == ["tkt-2"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"priority": "P9"},
        {"status": "resolved", "resolved_at": None},
        {"status": "open", "resolved_at": "2026-04-15T08:00:00Z"},
        {"created_at": "2026-04-15T06:00:00"},
    ],
)
def test_create_ticket_invalid_returns_422(
    client: TestClient, overrides: dict[str, object]
) -> None:
    client.post("/api/v1/customers", json=_customer_payload())
    response = client.post("/api/v1/tickets", json=_ticket_payload(**overrides))  # type: ignore[arg-type]
    assert response.status_code == 422


def test_usage_metric_crud_filters_and_validation(client: TestClient) -> None:
    metric_payload = {
        "customer_id": "cus-1",
        "metric_name": "active_seats",
        "value": "12.5",
        "recorded_at": "2026-04-10T12:00:00Z",
    }
    # Missing customer -> 404
    assert client.post("/api/v1/metrics", json=metric_payload).status_code == 404

    client.post("/api/v1/customers", json=_customer_payload("cus-1"))
    created = client.post("/api/v1/metrics", json=metric_payload)
    assert created.status_code == 201
    assert created.json()["value"] == "12.5"
    assert isinstance(created.json()["value"], str)

    client.post(
        "/api/v1/metrics",
        json={
            "customer_id": "cus-1",
            "metric_name": "api_calls",
            "value": 100,
            "recorded_at": "2026-04-12T12:00:00Z",
        },
    )

    filtered = client.get("/api/v1/metrics?customer_id=cus-1&metric_name=active_seats")
    assert filtered.status_code == 200
    assert len(filtered.json()) == 1
    assert filtered.json()[0]["metric_name"] == "active_seats"


@pytest.mark.parametrize(
    "bad_value, recorded_at",
    [
        (12.5, "2026-04-10T12:00:00Z"),
        (True, "2026-04-10T12:00:00Z"),
        (-1, "2026-04-10T12:00:00Z"),
        ("NaN", "2026-04-10T12:00:00Z"),
        (10, "2026-04-10T12:00:00"),
    ],
)
def test_create_usage_metric_invalid_returns_422(
    client: TestClient, bad_value: object, recorded_at: str
) -> None:
    client.post("/api/v1/customers", json=_customer_payload())
    response = client.post(
        "/api/v1/metrics",
        json={
            "customer_id": "cus-1",
            "metric_name": "active_seats",
            "value": bad_value,
            "recorded_at": recorded_at,
        },
    )
    assert response.status_code == 422


def test_customer_health_snapshots_history_and_portfolio_ranking(
    client: TestClient,
) -> None:
    as_of = "2026-04-15T12:00:00Z"

    # Missing customer -> 404
    assert client.get(f"/api/v1/customers/missing/health?as_of={as_of}").status_code == 404
    assert client.post(f"/api/v1/customers/missing/health/snapshots?as_of={as_of}").status_code == 404
    assert client.get("/api/v1/customers/missing/health/history").status_code == 404

    # Seed two customers: cus-risk (CRITICAL, $500 MRR) and cus-healthy (LOW, $100 MRR)
    client.post("/api/v1/customers", json=_customer_payload("cus-risk", "Risk Co"))
    client.post("/api/v1/customers", json=_customer_payload("cus-healthy", "Healthy Co"))
    client.post(
        "/api/v1/subscriptions",
        json=_subscription_payload("sub-risk", "cus-risk", "monthly", "500.00"),
    )
    client.post(
        "/api/v1/subscriptions",
        json=_subscription_payload("sub-healthy", "cus-healthy", "monthly", "100.00"),
    )
    client.post(
        "/api/v1/tickets",
        json=_ticket_payload("tkt-breach", "cus-risk", created_at="2026-04-15T06:00:00Z"),
    )
    # Severe drop (-60%) on active_seats for cus-risk
    client.post(
        "/api/v1/metrics",
        json={
            "customer_id": "cus-risk",
            "metric_name": "active_seats",
            "value": 100,
            "recorded_at": "2026-04-05T12:00:00Z",
        },
    )
    client.post(
        "/api/v1/metrics",
        json={
            "customer_id": "cus-risk",
            "metric_name": "active_seats",
            "value": 40,
            "recorded_at": "2026-04-13T12:00:00Z",
        },
    )

    # Pure GET health endpoint
    health_resp = client.get(
        f"/api/v1/customers/cus-risk/health?as_of={as_of}&metric_name=active_seats"
    )
    assert health_resp.status_code == 200
    health_body = health_resp.json()
    assert health_body["score"] == 35
    assert health_body["churn_risk"] == "critical"
    assert health_body["active_mrr"] == "500.00"
    assert isinstance(health_body["active_mrr"], str)
    assert health_body["sla_breached_ticket_ids"] == ["tkt-breach"]

    # Non-UTC as_of -> 422
    bad_tz = client.get("/api/v1/customers/cus-risk/health?as_of=2026-04-15T12:00:00")
    assert bad_tz.status_code == 422

    # Idempotent snapshot persistence: 201 first time, 200 on replay
    snap_1 = client.post(
        f"/api/v1/customers/cus-risk/health/snapshots?as_of={as_of}&metric_name=active_seats"
    )
    assert snap_1.status_code == 201
    assert snap_1.json()["created"] is True

    snap_2 = client.post(
        f"/api/v1/customers/cus-risk/health/snapshots?as_of={as_of}&metric_name=active_seats"
    )
    assert snap_2.status_code == 200
    assert snap_2.json()["created"] is False

    # History contains exactly 1 snapshot
    history = client.get("/api/v1/customers/cus-risk/health/history")
    assert history.status_code == 200
    assert len(history.json()) == 1
    assert history.json()[0]["score"] == 35

    # Portfolio ranked CRITICAL -> LOW
    portfolio = client.get(f"/api/v1/portfolio/health?as_of={as_of}&metric_name=active_seats")
    assert portfolio.status_code == 200
    assert [r["customer_id"] for r in portfolio.json()] == ["cus-risk", "cus-healthy"]


def test_api_evaluate_queues_dispatches_and_dedupes_on_repeat(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "api_automation.db"
    db_engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(db_engine)
    session_factory = sessionmaker(
        bind=db_engine, autoflush=False, expire_on_commit=False
    )
    dispatched: list[str] = []

    class RecordingNotifier:
        def send(self, event: AutomationEvent) -> None:
            dispatched.append(event.dedupe_key)

    def override_get_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    app.dependency_overrides[get_notifier] = lambda: RecordingNotifier()

    try:
        with TestClient(app) as file_client:
            # Empty DB -> queued_count == 0, notifier never invoked
            empty = file_client.post(
                "/api/v1/automation/evaluate?as_of=2026-04-15T12:00:00Z"
            )
            assert empty.status_code == 202
            assert empty.json() == {"queued_count": 0, "skipped_count": 0, "events": []}
            assert dispatched == []

            # Non-UTC as_of -> 422
            bad_tz = file_client.post(
                "/api/v1/automation/evaluate?as_of=2026-04-15T12:00:00"
            )
            assert bad_tz.status_code == 422

            # Seed a critical customer with breached P1 and severe usage drop
            file_client.post("/api/v1/customers", json=_customer_payload("cus-1"))
            file_client.post(
                "/api/v1/subscriptions",
                json=_subscription_payload("sub-1", "cus-1", "monthly", "500.00"),
            )
            file_client.post(
                "/api/v1/tickets",
                json=_ticket_payload(
                    "tkt-1", "cus-1", created_at="2026-04-15T06:00:00Z"
                ),
            )
            file_client.post(
                "/api/v1/metrics",
                json={
                    "customer_id": "cus-1",
                    "metric_name": "active_seats",
                    "value": 100,
                    "recorded_at": "2026-04-05T12:00:00Z",
                },
            )
            file_client.post(
                "/api/v1/metrics",
                json={
                    "customer_id": "cus-1",
                    "metric_name": "active_seats",
                    "value": 40,
                    "recorded_at": "2026-04-13T12:00:00Z",
                },
            )

            # First evaluate -> 202, 2 events queued & dispatched to SENT via fresh session
            first = file_client.post(
                "/api/v1/automation/evaluate?as_of=2026-04-15T12:00:00Z&metric_name=active_seats"
            )
            assert first.status_code == 202
            first_body = first.json()
            assert first_body["queued_count"] == 2
            assert first_body["skipped_count"] == 0
            assert len(dispatched) == 2

            logs = file_client.get("/api/v1/automation/logs?status=sent")
            assert logs.status_code == 200
            assert len(logs.json()) == 2
            assert all(row["status"] == "sent" for row in logs.json())

            # Repeat on the same UTC day -> queued_count=0, skipped_count=2, no re-dispatch
            second = file_client.post(
                "/api/v1/automation/evaluate?as_of=2026-04-15T18:00:00Z&metric_name=active_seats"
            )
            assert second.status_code == 202
            assert second.json()["queued_count"] == 0
            assert second.json()["skipped_count"] == 2
            assert len(dispatched) == 2
    finally:
        app.dependency_overrides.clear()
        db_engine.dispose()


def test_api_automation_logs_filters(tmp_path: Path) -> None:
    db_file = tmp_path / "api_logs.db"
    db_engine = create_db_engine(f"sqlite:///{db_file.as_posix()}")
    Base.metadata.create_all(db_engine)
    session_factory = sessionmaker(
        bind=db_engine, autoflush=False, expire_on_commit=False
    )

    class FailingNotifier:
        def send(self, event: AutomationEvent) -> None:
            raise RuntimeError("webhook down")

    def override_get_db() -> Generator[Session, None, None]:
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    app.dependency_overrides[get_notifier] = lambda: FailingNotifier()

    try:
        with TestClient(app) as file_client:
            file_client.post("/api/v1/customers", json=_customer_payload("cus-1"))
            file_client.post("/api/v1/customers", json=_customer_payload("cus-2"))
            file_client.post(
                "/api/v1/subscriptions",
                json=_subscription_payload("sub-1", "cus-1", "monthly", "200.00"),
            )
            file_client.post(
                "/api/v1/tickets",
                json=_ticket_payload(
                    "tkt-1", "cus-1", created_at="2026-04-15T06:00:00Z"
                ),
            )
            file_client.post(
                "/api/v1/automation/evaluate?as_of=2026-04-15T12:00:00Z"
            )

            # Invalid status -> 422
            assert (
                file_client.get("/api/v1/automation/logs?status=bogus").status_code
                == 422
            )

            # Filter by customer_id and status=failed (active sub keeps score at 65,
            # so only the P1 SLA breach fires)
            filtered = file_client.get(
                "/api/v1/automation/logs?customer_id=cus-1&status=failed"
            )
            assert filtered.status_code == 200
            rows = filtered.json()
            assert len(rows) == 1
            assert rows[0]["customer_id"] == "cus-1"
            assert rows[0]["action_type"] == "p1_sla_breach_alert"
            assert rows[0]["status"] == "failed"

            assert (
                file_client.get(
                    "/api/v1/automation/logs?customer_id=cus-2"
                ).json()
                == []
            )
    finally:
        app.dependency_overrides.clear()
        db_engine.dispose()


def test_ai_ask_and_brief_endpoints(client: TestClient) -> None:
    as_of = "2026-04-15T12:00:00Z"

    # Missing customer -> 404
    assert (
        client.post(
            "/api/v1/ai/ask",
            json={"customer_id": "missing", "question": "Status?", "as_of": as_of},
        ).status_code
        == 404
    )
    assert (
        client.get(f"/api/v1/ai/customers/missing/brief?as_of={as_of}").status_code
        == 404
    )

    # Seed customer + subscription
    client.post("/api/v1/customers", json=_customer_payload("cus-1"))
    client.post(
        "/api/v1/subscriptions",
        json=_subscription_payload("sub-1", "cus-1", "monthly", "500.00"),
    )

    # Validation errors -> 422
    assert (
        client.post(
            "/api/v1/ai/ask",
            json={"customer_id": "cus-1", "question": "   ", "as_of": as_of},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/ai/ask",
            json={"customer_id": "cus-1", "question": "x" * 1001, "as_of": as_of},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/ai/ask",
            json={
                "customer_id": "cus-1",
                "question": "Status?",
                "as_of": "2026-04-15T12:00:00",
            },
        ).status_code
        == 422
    )

    # Fallback mode when get_llm_client returns None
    app.dependency_overrides[get_llm_client] = lambda: None
    ask_fb = client.post(
        "/api/v1/ai/ask",
        json={
            "customer_id": "cus-1",
            "question": "What is their MRR?",
            "as_of": as_of,
        },
    )
    assert ask_fb.status_code == 200
    assert ask_fb.json()["mode"] == "fallback"
    assert ask_fb.json()["fallback_reason"] == "llm_unconfigured"
    assert "$500.00" in ask_fb.json()["answer"]

    brief_fb = client.get(f"/api/v1/ai/customers/cus-1/brief?as_of={as_of}")
    assert brief_fb.status_code == 200
    assert brief_fb.json()["mode"] == "fallback"
    assert brief_fb.json()["fallback_reason"] == "llm_unconfigured"

    # Mocked LLM mode stripping hallucinated source citations
    class FakeLLM:
        def generate_json(self, prompt: str) -> str:
            if "<USER_QUESTION>\n" in prompt:
                return json.dumps(
                    {
                        "answer": "MRR is $500.00.",
                        "key_metrics": {"active_mrr": "500.00"},
                        "sources": ["subscription:sub-1", "ticket:tkt-fake"],
                    }
                )
            return json.dumps(
                {
                    "executive_summary": "Acme Corp is healthy.",
                    "risk_highlights": [],
                    "recommended_actions": ["Maintain monitoring."],
                    "key_metrics": {"health_score": "100"},
                    "sources": ["customer:cus-1", "ticket:tkt-fake"],
                }
            )

    app.dependency_overrides[get_llm_client] = lambda: FakeLLM()
    ask_llm = client.post(
        "/api/v1/ai/ask",
        json={"customer_id": "cus-1", "question": "MRR?", "as_of": as_of},
    )
    assert ask_llm.status_code == 200
    assert ask_llm.json()["mode"] == "llm"
    assert ask_llm.json()["fallback_reason"] is None
    assert ask_llm.json()["sources"] == ["subscription:sub-1"]

    brief_llm = client.get(f"/api/v1/ai/customers/cus-1/brief?as_of={as_of}")
    assert brief_llm.status_code == 200
    assert brief_llm.json()["mode"] == "llm"
    assert brief_llm.json()["sources"] == ["customer:cus-1"]

