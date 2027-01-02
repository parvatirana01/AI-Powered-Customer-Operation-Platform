from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.automation.models import (
    AutomationEvent,
    AutomationRecord,
    AutomationStatus,
)
from app.db.models import (
    AutomationLogRow,
    CustomerRow,
    HealthSnapshotRow,
    SubscriptionRow,
    SupportTicketRow,
    UsageMetricRow,
)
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
from app.ingestion.csv_io import import_customers_csv, import_subscriptions_csv
from app.intelligence.models import ChurnRisk, HealthReport


@dataclass(frozen=True)
class SeedResult:
    customers_inserted: int
    customers_skipped: int
    subscriptions_inserted: int
    subscriptions_skipped: int
    customer_errors: int
    subscription_errors: int


def _as_utc(value: datetime) -> datetime:
    """Normalize a datetime read from SQLite or passed by callers to UTC-aware."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _money(value: Decimal) -> Decimal:
    return Decimal(value).quantize(Decimal("0.01"))


# --- Customer mappers & repository ---


def _customer_to_row(customer: Customer) -> CustomerRow:
    return CustomerRow(
        customer_id=customer.customer_id,
        name=customer.name,
        tier=customer.tier.value,
        created_at=_as_utc(customer.created_at),
    )


def _row_to_customer(row: CustomerRow) -> Customer:
    return Customer(
        customer_id=row.customer_id,
        name=row.name,
        tier=CustomerTier(row.tier),
        created_at=_as_utc(row.created_at),
    )


def save_customer(session: Session, customer: Customer) -> CustomerRow:
    row = session.merge(_customer_to_row(customer))
    session.flush()
    return row


def get_customer(session: Session, customer_id: str) -> Customer | None:
    row = session.get(CustomerRow, customer_id)
    return _row_to_customer(row) if row is not None else None


def list_customers(session: Session) -> list[Customer]:
    rows = session.scalars(
        select(CustomerRow).order_by(CustomerRow.customer_id)
    ).all()
    return [_row_to_customer(row) for row in rows]


# --- Subscription mappers & repository ---


def _subscription_to_row(subscription: Subscription) -> SubscriptionRow:
    return SubscriptionRow(
        subscription_id=subscription.subscription_id,
        customer_id=subscription.customer_id,
        billing_cycle=subscription.billing_cycle.value,
        amount=_money(subscription.amount),
        status=subscription.status.value,
        start_date=subscription.start_date,
        end_date=subscription.end_date,
    )


def _row_to_subscription(row: SubscriptionRow) -> Subscription:
    return Subscription(
        subscription_id=row.subscription_id,
        customer_id=row.customer_id,
        billing_cycle=BillingCycle(row.billing_cycle),
        amount=_money(row.amount),
        status=SubscriptionStatus(row.status),
        start_date=row.start_date,
        end_date=row.end_date,
    )


def save_subscription(session: Session, subscription: Subscription) -> SubscriptionRow:
    row = session.merge(_subscription_to_row(subscription))
    session.flush()
    return row


def get_subscription(session: Session, subscription_id: str) -> Subscription | None:
    row = session.get(SubscriptionRow, subscription_id)
    return _row_to_subscription(row) if row is not None else None


def list_subscriptions(
    session: Session, customer_id: str | None = None
) -> list[Subscription]:
    stmt = select(SubscriptionRow).order_by(SubscriptionRow.subscription_id)
    if customer_id is not None:
        stmt = stmt.where(SubscriptionRow.customer_id == customer_id)
    rows = session.scalars(stmt).all()
    return [_row_to_subscription(row) for row in rows]


# --- SupportTicket mappers & repository ---


def _ticket_to_row(ticket: SupportTicket) -> SupportTicketRow:
    return SupportTicketRow(
        ticket_id=ticket.ticket_id,
        customer_id=ticket.customer_id,
        priority=ticket.priority.value,
        status=ticket.status.value,
        created_at=_as_utc(ticket.created_at),
        resolved_at=(
            _as_utc(ticket.resolved_at) if ticket.resolved_at is not None else None
        ),
    )


def _row_to_ticket(row: SupportTicketRow) -> SupportTicket:
    return SupportTicket(
        ticket_id=row.ticket_id,
        customer_id=row.customer_id,
        priority=TicketPriority(row.priority),
        status=TicketStatus(row.status),
        created_at=_as_utc(row.created_at),
        resolved_at=(
            _as_utc(row.resolved_at) if row.resolved_at is not None else None
        ),
    )


def save_ticket(session: Session, ticket: SupportTicket) -> SupportTicketRow:
    row = session.merge(_ticket_to_row(ticket))
    session.flush()
    return row


def get_ticket(session: Session, ticket_id: str) -> SupportTicket | None:
    row = session.get(SupportTicketRow, ticket_id)
    return _row_to_ticket(row) if row is not None else None


def list_tickets(
    session: Session, customer_id: str | None = None
) -> list[SupportTicket]:
    stmt = select(SupportTicketRow).order_by(SupportTicketRow.ticket_id)
    if customer_id is not None:
        stmt = stmt.where(SupportTicketRow.customer_id == customer_id)
    rows = session.scalars(stmt).all()
    return [_row_to_ticket(row) for row in rows]


# --- UsageMetric mappers & repository ---


def _metric_to_row(metric: UsageMetric) -> UsageMetricRow:
    value = (
        Decimal(metric.value) if isinstance(metric.value, int) else metric.value
    )
    return UsageMetricRow(
        customer_id=metric.customer_id,
        metric_name=metric.metric_name,
        value=value,
        recorded_at=_as_utc(metric.recorded_at),
    )


def _row_to_metric(row: UsageMetricRow) -> UsageMetric:
    return UsageMetric(
        customer_id=row.customer_id,
        metric_name=row.metric_name,
        value=Decimal(row.value),
        recorded_at=_as_utc(row.recorded_at),
    )


def add_usage_metric(session: Session, metric: UsageMetric) -> UsageMetricRow:
    row = _metric_to_row(metric)
    session.add(row)
    session.flush()
    return row


def list_usage_metrics(
    session: Session,
    customer_id: str | None = None,
    metric_name: str | None = None,
) -> list[UsageMetric]:
    stmt = select(UsageMetricRow).order_by(
        UsageMetricRow.recorded_at, UsageMetricRow.id
    )
    if customer_id is not None:
        stmt = stmt.where(UsageMetricRow.customer_id == customer_id)
    if metric_name is not None:
        stmt = stmt.where(UsageMetricRow.metric_name == metric_name)
    rows = session.scalars(stmt).all()
    return [_row_to_metric(row) for row in rows]


# --- HealthReport snapshot mappers & repository ---


def _report_to_snapshot_row(report: HealthReport) -> HealthSnapshotRow:
    usage_pct = (
        Decimal(str(round(report.usage_change_pct, 2)))
        if report.usage_change_pct is not None
        else None
    )
    return HealthSnapshotRow(
        customer_id=report.customer_id,
        as_of=_as_utc(report.as_of),
        score=report.score,
        churn_risk=report.churn_risk.value,
        active_mrr=_money(report.active_mrr),
        usage_change_pct=usage_pct,
        open_p1_count=report.open_p1_count,
        sla_breached_ticket_ids=json.dumps(list(report.sla_breached_ticket_ids)),
        reasons=json.dumps(list(report.reasons)),
    )


def _snapshot_row_to_report(row: HealthSnapshotRow) -> HealthReport:
    return HealthReport(
        customer_id=row.customer_id,
        as_of=_as_utc(row.as_of),
        score=row.score,
        churn_risk=ChurnRisk(row.churn_risk),
        active_mrr=_money(row.active_mrr),
        usage_change_pct=(
            float(row.usage_change_pct)
            if row.usage_change_pct is not None
            else None
        ),
        open_p1_count=row.open_p1_count,
        sla_breached_ticket_ids=tuple(json.loads(row.sla_breached_ticket_ids)),
        reasons=tuple(json.loads(row.reasons)),
    )


def save_health_report(
    session: Session, report: HealthReport
) -> tuple[HealthSnapshotRow, bool]:
    """Persist a HealthReport idempotently keyed by (customer_id, as_of).

    Returns (row, created). If a snapshot already exists for that customer and
    UTC timestamp, returns the existing row with created=False without inserting
    a duplicate.
    """
    as_of_utc = _as_utc(report.as_of)
    existing = session.scalar(
        select(HealthSnapshotRow).where(
            HealthSnapshotRow.customer_id == report.customer_id,
            HealthSnapshotRow.as_of == as_of_utc,
        )
    )
    if existing is not None:
        return existing, False

    row = _report_to_snapshot_row(report)
    session.add(row)
    session.flush()
    return row, True


def list_health_history(session: Session, customer_id: str) -> list[HealthReport]:
    """Return all health snapshots for a customer ordered chronologically."""
    rows = session.scalars(
        select(HealthSnapshotRow)
        .where(HealthSnapshotRow.customer_id == customer_id)
        .order_by(HealthSnapshotRow.as_of, HealthSnapshotRow.id)
    ).all()
    return [_snapshot_row_to_report(row) for row in rows]


# --- Automation log mappers & repository ---


def _row_to_automation_record(row: AutomationLogRow) -> AutomationRecord:
    return AutomationRecord(
        id=row.id,
        customer_id=row.customer_id,
        dedupe_key=row.dedupe_key,
        action_type=row.action_type,
        status=AutomationStatus(row.status),
        payload=json.loads(row.payload),
        created_at=_as_utc(row.created_at),
    )


def record_automation_event(
    session: Session,
    event: AutomationEvent,
    status: AutomationStatus = AutomationStatus.PENDING,
) -> tuple[AutomationRecord, bool]:
    """Persist an AutomationEvent idempotently keyed by dedupe_key.

    Uses a lookup fast-path plus a savepoint (`begin_nested`) catching
    `IntegrityError` so concurrent inserts race safely without poisoning the
    outer transaction. Flush-only (caller owns commit/rollback).
    """
    existing = session.scalar(
        select(AutomationLogRow).where(
            AutomationLogRow.dedupe_key == event.dedupe_key
        )
    )
    if existing is not None:
        return _row_to_automation_record(existing), False

    row = AutomationLogRow(
        customer_id=event.customer_id,
        dedupe_key=event.dedupe_key,
        action_type=event.action_type,
        status=status.value,
        payload=json.dumps(event.payload),
        created_at=_as_utc(event.created_at),
    )
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError:
        existing = session.scalar(
            select(AutomationLogRow).where(
                AutomationLogRow.dedupe_key == event.dedupe_key
            )
        )
        if existing is None:
            raise
        return _row_to_automation_record(existing), False

    return _row_to_automation_record(row), True


def update_automation_status(
    session: Session,
    dedupe_key: str,
    status: AutomationStatus,
) -> AutomationRecord | None:
    """Update the status of an automation log entry by dedupe_key (flush-only)."""
    row = session.scalar(
        select(AutomationLogRow).where(AutomationLogRow.dedupe_key == dedupe_key)
    )
    if row is None:
        return None
    row.status = status.value
    session.flush()
    return _row_to_automation_record(row)


def list_automation_logs(
    session: Session,
    customer_id: str | None = None,
    status: AutomationStatus | None = None,
) -> list[AutomationRecord]:
    """List automation log records deterministically ordered by (created_at, id)."""
    stmt = select(AutomationLogRow).order_by(
        AutomationLogRow.created_at, AutomationLogRow.id
    )
    if customer_id is not None:
        stmt = stmt.where(AutomationLogRow.customer_id == customer_id)
    if status is not None:
        stmt = stmt.where(AutomationLogRow.status == status.value)
    rows = session.scalars(stmt).all()
    return [_row_to_automation_record(row) for row in rows]


# --- Idempotent CSV seeding ---


def seed_from_csv(
    session: Session,
    customers_csv: Path,
    subscriptions_csv: Path,
) -> SeedResult:
    """Load customers and subscriptions CSVs into the database idempotently.

    Existing primary keys are skipped rather than overwritten, so re-running
    seeding leaves table contents unchanged.
    """
    customers_result = import_customers_csv(customers_csv)
    subscriptions_result = import_subscriptions_csv(subscriptions_csv)

    customers_inserted = 0
    customers_skipped = 0
    for customer in customers_result.records:
        if session.get(CustomerRow, customer.customer_id) is not None:
            customers_skipped += 1
            continue
        session.add(_customer_to_row(customer))
        customers_inserted += 1

    # Flush customers so foreign-key checks pass for subscriptions.
    session.flush()

    subscriptions_inserted = 0
    subscriptions_skipped = 0
    for subscription in subscriptions_result.records:
        if session.get(SubscriptionRow, subscription.subscription_id) is not None:
            subscriptions_skipped += 1
            continue
        session.add(_subscription_to_row(subscription))
        subscriptions_inserted += 1

    session.commit()
    return SeedResult(
        customers_inserted=customers_inserted,
        customers_skipped=customers_skipped,
        subscriptions_inserted=subscriptions_inserted,
        subscriptions_skipped=subscriptions_skipped,
        customer_errors=len(customers_result.errors),
        subscription_errors=len(subscriptions_result.errors),
    )
