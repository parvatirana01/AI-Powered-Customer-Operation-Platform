from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from app.db.models import Base
from app.db.repositories import (
    add_usage_metric,
    get_customer,
    get_subscription,
    get_ticket,
    list_customers,
    list_health_history,
    list_subscriptions,
    list_tickets,
    list_usage_metrics,
    save_customer,
    save_health_report,
    save_subscription,
    save_ticket,
    seed_from_csv,
)
from app.db.session import create_db_engine
from app.domain.models import (
    BillingCycle,
    Customer,
    CustomerTier,
    Subscription,
    SubscriptionStatus,
    SupportTicket,
    TicketPriority,
    TicketStatus,
    UsageMetric,
)
from app.intelligence.models import ChurnRisk, HealthReport

NOW = datetime(2026, 4, 15, 12, 0, tzinfo=timezone.utc)
DATA_DIR = Path(__file__).resolve().parents[1] / "data"
REPO_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture()
def session() -> Session:
    db_engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(db_engine)
    with Session(db_engine) as db_session:
        yield db_session
    db_engine.dispose()


def _customer(customer_id: str = "cus-1") -> Customer:
    return Customer(
        customer_id=customer_id,
        name="Acme Corp",
        tier=CustomerTier.ENTERPRISE,
        created_at=NOW,
    )


def test_customer_round_trip_preserves_utc(session: Session) -> None:
    customer = _customer()
    save_customer(session, customer)
    session.commit()

    loaded = get_customer(session, "cus-1")
    assert loaded == customer
    assert loaded is not None
    assert loaded.created_at.utcoffset() == timedelta(0)
    assert list_customers(session) == [customer]


def test_subscription_round_trip_preserves_decimal_and_dates(session: Session) -> None:
    save_customer(session, _customer())
    sub_open = Subscription(
        subscription_id="sub-1",
        customer_id="cus-1",
        billing_cycle=BillingCycle.MONTHLY,
        amount=Decimal("99.95"),
        status=SubscriptionStatus.ACTIVE,
        start_date=date(2026, 1, 1),
        end_date=None,
    )
    sub_ended = Subscription(
        subscription_id="sub-2",
        customer_id="cus-1",
        billing_cycle=BillingCycle.ANNUAL,
        amount=Decimal("1200.00"),
        status=SubscriptionStatus.CHURNED,
        start_date=date(2025, 1, 1),
        end_date=date(2026, 1, 1),
    )
    save_subscription(session, sub_open)
    save_subscription(session, sub_ended)
    session.commit()

    loaded = get_subscription(session, "sub-1")
    assert loaded == sub_open
    assert isinstance(loaded.amount, Decimal)  # type: ignore[union-attr]
    assert list_subscriptions(session, customer_id="cus-1") == [sub_open, sub_ended]


def test_ticket_round_trip_preserves_utc_and_resolved_at(session: Session) -> None:
    save_customer(session, _customer())
    open_ticket = SupportTicket(
        ticket_id="tkt-1",
        customer_id="cus-1",
        priority=TicketPriority.P1,
        status=TicketStatus.OPEN,
        created_at=NOW,
    )
    resolved_ticket = SupportTicket(
        ticket_id="tkt-2",
        customer_id="cus-1",
        priority=TicketPriority.P2,
        status=TicketStatus.RESOLVED,
        created_at=NOW - timedelta(hours=5),
        resolved_at=NOW - timedelta(hours=1),
    )
    save_ticket(session, open_ticket)
    save_ticket(session, resolved_ticket)
    session.commit()

    loaded_open = get_ticket(session, "tkt-1")
    loaded_resolved = get_ticket(session, "tkt-2")
    assert loaded_open == open_ticket
    assert loaded_resolved == resolved_ticket
    assert loaded_resolved is not None and loaded_resolved.resolved_at is not None
    assert loaded_resolved.resolved_at.utcoffset() == timedelta(0)
    assert list_tickets(session, customer_id="cus-1") == [open_ticket, resolved_ticket]


def test_usage_metric_round_trip_preserves_decimal_and_filters(session: Session) -> None:
    save_customer(session, _customer())
    metric_1 = UsageMetric(
        customer_id="cus-1",
        metric_name="api_calls",
        value=Decimal("12.50"),
        recorded_at=NOW - timedelta(hours=2),
    )
    metric_2 = UsageMetric(
        customer_id="cus-1",
        metric_name="active_seats",
        value=42,
        recorded_at=NOW,
    )
    add_usage_metric(session, metric_1)
    add_usage_metric(session, metric_2)
    session.commit()

    all_metrics = list_usage_metrics(session, customer_id="cus-1")
    assert len(all_metrics) == 2
    assert all_metrics[0].metric_name == "api_calls"
    assert all_metrics[0].value == Decimal("12.50")
    assert all_metrics[0].recorded_at.utcoffset() == timedelta(0)
    assert isinstance(all_metrics[0].value, Decimal)

    seats_only = list_usage_metrics(
        session, customer_id="cus-1", metric_name="active_seats"
    )
    assert len(seats_only) == 1
    assert seats_only[0].value == Decimal("42")


def test_health_report_save_is_idempotent_and_preserves_history(session: Session) -> None:
    save_customer(session, _customer())
    earlier = HealthReport(
        customer_id="cus-1",
        as_of=NOW - timedelta(days=7),
        score=90,
        churn_risk=ChurnRisk.LOW,
        active_mrr=Decimal("1000.00"),
        usage_change_pct=None,
        open_p1_count=0,
        sla_breached_ticket_ids=(),
        reasons=("No active risk signals detected",),
    )
    later = HealthReport(
        customer_id="cus-1",
        as_of=NOW,
        score=35,
        churn_risk=ChurnRisk.CRITICAL,
        active_mrr=Decimal("1000.00"),
        usage_change_pct=-60.25,
        open_p1_count=1,
        sla_breached_ticket_ids=("tkt-1",),
        reasons=("Severe usage drop of -60.25% (-30)", "1 open P1 ticket(s) (-20)"),
    )

    _, created_1 = save_health_report(session, earlier)
    _, created_2 = save_health_report(session, later)
    _, created_dup = save_health_report(session, later)
    session.commit()

    assert created_1 is True
    assert created_2 is True
    assert created_dup is False

    history = list_health_history(session, "cus-1")
    assert history == [earlier, later]
    assert history[0].as_of.utcoffset() == timedelta(0)
    assert isinstance(history[1].active_mrr, Decimal)
    assert history[1].usage_change_pct == -60.25


def test_seed_from_csv_is_idempotent(session: Session) -> None:
    customers_csv = DATA_DIR / "sample_customers.csv"
    subscriptions_csv = DATA_DIR / "sample_subscriptions.csv"

    first = seed_from_csv(session, customers_csv, subscriptions_csv)
    assert first.customers_inserted == 6
    assert first.customers_skipped == 0
    assert first.subscriptions_inserted == 6
    assert first.subscriptions_skipped == 0
    assert first.customer_errors == 0
    assert first.subscription_errors == 0

    second = seed_from_csv(session, customers_csv, subscriptions_csv)
    assert second.customers_inserted == 0
    assert second.customers_skipped == 6
    assert second.subscriptions_inserted == 0
    assert second.subscriptions_skipped == 6
    assert len(list_customers(session)) == 6
    assert len(list_subscriptions(session)) == 6


def test_alembic_upgrade_downgrade_upgrade_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "alembic_roundtrip.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)

    alembic_cfg = Config(str(REPO_ROOT / "alembic.ini"))
    expected_tables = {
        "customers",
        "subscriptions",
        "support_tickets",
        "usage_metrics",
        "health_snapshots",
        "automation_logs",
    }

    command.upgrade(alembic_cfg, "head")
    db_engine = create_db_engine(db_url)
    try:
        assert expected_tables.issubset(set(inspect(db_engine).get_table_names()))
    finally:
        db_engine.dispose()

    command.downgrade(alembic_cfg, "base")
    db_engine = create_db_engine(db_url)
    try:
        assert expected_tables.isdisjoint(set(inspect(db_engine).get_table_names()))
    finally:
        db_engine.dispose()

    command.upgrade(alembic_cfg, "head")
    db_engine = create_db_engine(db_url)
    try:
        assert expected_tables.issubset(set(inspect(db_engine).get_table_names()))
    finally:
        db_engine.dispose()
