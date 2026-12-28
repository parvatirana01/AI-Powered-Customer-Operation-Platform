from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models import (
    AutomationLogRow,
    Base,
    CustomerRow,
    HealthSnapshotRow,
    SubscriptionRow,
)
from app.db.session import create_db_engine

NOW = datetime(2026, 4, 15, 12, 0, tzinfo=timezone.utc)


@pytest.fixture()
def session() -> Session:
    db_engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(db_engine)
    with Session(db_engine) as db_session:
        yield db_session
    db_engine.dispose()


def _seed_customer(session: Session, customer_id: str = "cus-1") -> CustomerRow:
    customer = CustomerRow(
        customer_id=customer_id,
        name="Acme Corp",
        tier="growth",
        created_at=NOW,
    )
    session.add(customer)
    session.commit()
    return customer


def test_all_six_tables_exist(session: Session) -> None:
    inspector = inspect(session.get_bind())
    tables = set(inspector.get_table_names())
    assert tables == {
        "customers",
        "subscriptions",
        "support_tickets",
        "usage_metrics",
        "health_snapshots",
        "automation_logs",
    }


def test_foreign_key_enforcement_rejects_orphan_subscription(session: Session) -> None:
    sub = SubscriptionRow(
        subscription_id="sub-orphan",
        customer_id="missing-customer",
        billing_cycle="monthly",
        amount=Decimal("100.00"),
        status="active",
        start_date=date(2026, 1, 1),
    )
    session.add(sub)
    with pytest.raises(IntegrityError):
        session.commit()


def test_check_constraint_rejects_negative_subscription_amount(session: Session) -> None:
    _seed_customer(session)
    sub = SubscriptionRow(
        subscription_id="sub-neg",
        customer_id="cus-1",
        billing_cycle="monthly",
        amount=Decimal("-10.00"),
        status="paused",
        start_date=date(2026, 1, 1),
    )
    session.add(sub)
    with pytest.raises(IntegrityError):
        session.commit()


def test_check_constraint_rejects_health_snapshot_score_out_of_range(
    session: Session,
) -> None:
    _seed_customer(session)
    snapshot = HealthSnapshotRow(
        customer_id="cus-1",
        as_of=NOW,
        score=150,
        churn_risk="low",
        active_mrr=Decimal("100.00"),
        usage_change_pct=None,
        open_p1_count=0,
        sla_breached_ticket_ids="[]",
        reasons="[]",
    )
    session.add(snapshot)
    with pytest.raises(IntegrityError):
        session.commit()


def test_unique_constraint_rejects_duplicate_health_snapshot(session: Session) -> None:
    _seed_customer(session)
    first = HealthSnapshotRow(
        customer_id="cus-1",
        as_of=NOW,
        score=85,
        churn_risk="low",
        active_mrr=Decimal("100.00"),
        usage_change_pct=Decimal("5.00"),
        open_p1_count=0,
        sla_breached_ticket_ids="[]",
        reasons="[]",
    )
    duplicate = HealthSnapshotRow(
        customer_id="cus-1",
        as_of=NOW,
        score=70,
        churn_risk="medium",
        active_mrr=Decimal("100.00"),
        usage_change_pct=Decimal("-10.00"),
        open_p1_count=0,
        sla_breached_ticket_ids="[]",
        reasons="[]",
    )
    session.add(first)
    session.commit()

    session.add(duplicate)
    with pytest.raises(IntegrityError):
        session.commit()


def test_unique_constraint_rejects_duplicate_automation_dedupe_key(
    session: Session,
) -> None:
    _seed_customer(session)
    first = AutomationLogRow(
        customer_id="cus-1",
        dedupe_key="alert:cus-1:2026-04-15",
        action_type="slack_alert",
        status="sent",
        payload="{}",
        created_at=NOW,
    )
    duplicate = AutomationLogRow(
        customer_id="cus-1",
        dedupe_key="alert:cus-1:2026-04-15",
        action_type="slack_alert",
        status="pending",
        payload="{}",
        created_at=NOW,
    )
    session.add(first)
    session.commit()

    session.add(duplicate)
    with pytest.raises(IntegrityError):
        session.commit()
