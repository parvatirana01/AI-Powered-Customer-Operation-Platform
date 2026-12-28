from collections.abc import Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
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
