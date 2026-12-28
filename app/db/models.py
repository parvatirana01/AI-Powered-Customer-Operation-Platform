from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Shared SQLAlchemy 2.0 declarative base for all database tables."""


class CustomerRow(Base):
    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint(
            "tier IN ('starter', 'growth', 'enterprise')",
            name="ck_customers_tier",
        ),
        CheckConstraint(
            "length(trim(name)) > 0",
            name="ck_customers_name_non_empty",
        ),
    )

    customer_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    tier: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SubscriptionRow(Base):
    __tablename__ = "subscriptions"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_subscriptions_amount_non_negative"),
        CheckConstraint(
            "billing_cycle IN ('monthly', 'annual')",
            name="ck_subscriptions_billing_cycle",
        ),
        CheckConstraint(
            "status IN ('trial', 'active', 'paused', 'churned')",
            name="ck_subscriptions_status",
        ),
        CheckConstraint(
            "end_date IS NULL OR end_date >= start_date",
            name="ck_subscriptions_date_range",
        ),
        CheckConstraint(
            "NOT (status = 'active' AND amount = 0)",
            name="ck_subscriptions_active_amount_positive",
        ),
        Index("ix_subscriptions_customer_id", "customer_id"),
        Index("ix_subscriptions_status", "status"),
    )

    subscription_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("customers.customer_id", ondelete="CASCADE"),
        nullable=False,
    )
    billing_cycle: Mapped[str] = mapped_column(String(32), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)


class SupportTicketRow(Base):
    __tablename__ = "support_tickets"
    __table_args__ = (
        CheckConstraint(
            "priority IN ('P1', 'P2', 'P3', 'P4')",
            name="ck_support_tickets_priority",
        ),
        CheckConstraint(
            "status IN ('open', 'in_progress', 'resolved', 'closed')",
            name="ck_support_tickets_status",
        ),
        CheckConstraint(
            "resolved_at IS NULL OR resolved_at >= created_at",
            name="ck_support_tickets_resolved_after_created",
        ),
        CheckConstraint(
            "(status IN ('resolved', 'closed') AND resolved_at IS NOT NULL) "
            "OR (status IN ('open', 'in_progress') AND resolved_at IS NULL)",
            name="ck_support_tickets_status_resolved_at",
        ),
        Index("ix_support_tickets_customer_status", "customer_id", "status"),
    )

    ticket_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("customers.customer_id", ondelete="CASCADE"),
        nullable=False,
    )
    priority: Mapped[str] = mapped_column(String(8), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class UsageMetricRow(Base):
    __tablename__ = "usage_metrics"
    __table_args__ = (
        CheckConstraint(
            "length(trim(metric_name)) > 0",
            name="ck_usage_metrics_name_non_empty",
        ),
        CheckConstraint("value >= 0", name="ck_usage_metrics_value_non_negative"),
        Index(
            "ix_usage_metrics_customer_metric_time",
            "customer_id",
            "metric_name",
            "recorded_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("customers.customer_id", ondelete="CASCADE"),
        nullable=False,
    )
    metric_name: Mapped[str] = mapped_column(String(128), nullable=False)
    value: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class HealthSnapshotRow(Base):
    __tablename__ = "health_snapshots"
    __table_args__ = (
        UniqueConstraint(
            "customer_id",
            "as_of",
            name="uq_health_snapshots_customer_as_of",
        ),
        CheckConstraint(
            "score >= 0 AND score <= 100",
            name="ck_health_snapshots_score_range",
        ),
        CheckConstraint(
            "churn_risk IN ('low', 'medium', 'critical')",
            name="ck_health_snapshots_churn_risk",
        ),
        CheckConstraint(
            "active_mrr >= 0",
            name="ck_health_snapshots_active_mrr_non_negative",
        ),
        CheckConstraint(
            "open_p1_count >= 0",
            name="ck_health_snapshots_open_p1_non_negative",
        ),
        Index("ix_health_snapshots_risk_mrr", "churn_risk", "active_mrr"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("customers.customer_id", ondelete="CASCADE"),
        nullable=False,
    )
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    churn_risk: Mapped[str] = mapped_column(String(16), nullable=False)
    active_mrr: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    usage_change_pct: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 2), nullable=True
    )
    open_p1_count: Mapped[int] = mapped_column(Integer, nullable=False)
    sla_breached_ticket_ids: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]"
    )
    reasons: Mapped[str] = mapped_column(Text, nullable=False, default="[]")


class AutomationLogRow(Base):
    __tablename__ = "automation_logs"
    __table_args__ = (
        UniqueConstraint("dedupe_key", name="uq_automation_logs_dedupe_key"),
        CheckConstraint(
            "length(trim(dedupe_key)) > 0",
            name="ck_automation_logs_dedupe_key_non_empty",
        ),
        CheckConstraint(
            "status IN ('pending', 'sent', 'skipped', 'failed')",
            name="ck_automation_logs_status",
        ),
        Index("ix_automation_logs_customer_created", "customer_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("customers.customer_id", ondelete="CASCADE"),
        nullable=False,
    )
    dedupe_key: Mapped[str] = mapped_column(String(255), nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
