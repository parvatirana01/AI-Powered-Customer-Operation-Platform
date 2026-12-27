from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum

from app.domain.exceptions import InvalidEntityError, InvalidSubscriptionError


class CustomerTier(Enum):
    STARTER = "starter"
    GROWTH = "growth"
    ENTERPRISE = "enterprise"


class BillingCycle(Enum):
    MONTHLY = "monthly"
    ANNUAL = "annual"


class SubscriptionStatus(Enum):
    TRIAL = "trial"
    ACTIVE = "active"
    PAUSED = "paused"
    CHURNED = "churned"


class TicketPriority(Enum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"
    P4 = "P4"


class TicketStatus(Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


_TERMINAL_TICKET_STATUSES = {TicketStatus.RESOLVED, TicketStatus.CLOSED}


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _ensure_utc(value: datetime, field_name: str) -> None:
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise InvalidEntityError(f"{field_name} must be UTC-aware")


def _ensure_non_empty(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise InvalidEntityError(f"{field_name} must be a non-empty string")


@dataclass
class Customer:
    customer_id: str
    name: str
    tier: CustomerTier
    created_at: datetime

    def __post_init__(self) -> None:
        if not self.customer_id.strip() or not self.name.strip():
            raise InvalidEntityError("customer_id and name are required")
        if not isinstance(self.tier, CustomerTier):
            raise InvalidEntityError("tier must be a CustomerTier")
        if self.created_at.utcoffset() != timedelta(0):
            raise InvalidEntityError("created_at must be UTC-aware")


@dataclass
class Subscription:
    subscription_id: str
    customer_id: str
    billing_cycle: BillingCycle
    amount: Decimal
    status: SubscriptionStatus
    start_date: date
    end_date: date | None = None

    def __post_init__(self) -> None:
        if not self.subscription_id.strip() or not self.customer_id.strip():
            raise InvalidSubscriptionError("IDs are required")
        if not isinstance(self.billing_cycle, BillingCycle):
            raise InvalidSubscriptionError("invalid billing_cycle")
        if not isinstance(self.status, SubscriptionStatus):
            raise InvalidSubscriptionError("invalid status")
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite():
            raise InvalidSubscriptionError("amount must be a finite Decimal")
        if self.amount < 0:
            raise InvalidSubscriptionError("amount cannot be negative")
        if self.amount == 0 and self.status is SubscriptionStatus.ACTIVE:
            raise InvalidSubscriptionError("active subscriptions need amount > 0")
        if self.end_date is not None and self.end_date < self.start_date:
            raise InvalidSubscriptionError("end_date is before start_date")

    @property
    def mrr(self) -> Decimal:
        """Only active subscriptions count as recurring revenue."""
        if self.status is not SubscriptionStatus.ACTIVE:
            return Decimal("0.00")
        months = 12 if self.billing_cycle is BillingCycle.ANNUAL else 1
        return _money(self.amount / months)

    @property
    def arr(self) -> Decimal:
        if self.status is not SubscriptionStatus.ACTIVE:
            return Decimal("0.00")
        times = 12 if self.billing_cycle is BillingCycle.MONTHLY else 1
        return _money(self.amount * times)


@dataclass
class SupportTicket:
    ticket_id: str
    customer_id: str
    priority: TicketPriority
    status: TicketStatus
    created_at: datetime
    resolved_at: datetime | None = None

    def __post_init__(self) -> None:
        _ensure_non_empty(self.ticket_id, "ticket_id")
        _ensure_non_empty(self.customer_id, "customer_id")
        if not isinstance(self.priority, TicketPriority):
            raise InvalidEntityError("priority must be a TicketPriority")
        if not isinstance(self.status, TicketStatus):
            raise InvalidEntityError("status must be a TicketStatus")
        _ensure_utc(self.created_at, "created_at")

        if self.resolved_at is not None:
            _ensure_utc(self.resolved_at, "resolved_at")
            if self.resolved_at < self.created_at:
                raise InvalidEntityError("resolved_at cannot be before created_at")

        if self.status in _TERMINAL_TICKET_STATUSES and self.resolved_at is None:
            raise InvalidEntityError(
                f"{self.status.value} tickets must have resolved_at set"
            )
        if self.status not in _TERMINAL_TICKET_STATUSES and self.resolved_at is not None:
            raise InvalidEntityError(
                f"{self.status.value} tickets cannot have resolved_at set"
            )

    def age_hours(self, as_of: datetime) -> float:
        """Return ticket age in hours; resolved/closed tickets stop aging at resolved_at."""
        _ensure_utc(as_of, "as_of")
        if as_of < self.created_at:
            raise InvalidEntityError("as_of cannot be before created_at")
        end = (
            min(as_of, self.resolved_at)
            if self.resolved_at is not None
            else as_of
        )
        return (end - self.created_at).total_seconds() / 3600


@dataclass(frozen=True)
class UsageMetric:
    """Immutable historical usage event recorded for a customer."""

    customer_id: str
    metric_name: str
    value: Decimal | int
    recorded_at: datetime

    def __post_init__(self) -> None:
        _ensure_non_empty(self.customer_id, "customer_id")
        _ensure_non_empty(self.metric_name, "metric_name")
        if isinstance(self.value, bool) or not isinstance(self.value, (Decimal, int)):
            raise InvalidEntityError("value must be a Decimal or int (not bool)")
        if isinstance(self.value, Decimal) and not self.value.is_finite():
            raise InvalidEntityError("value must be finite")
        if self.value < 0:
            raise InvalidEntityError("value cannot be negative")
        _ensure_utc(self.recorded_at, "recorded_at")
