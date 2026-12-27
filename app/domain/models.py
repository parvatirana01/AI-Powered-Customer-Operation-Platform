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


def _money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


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