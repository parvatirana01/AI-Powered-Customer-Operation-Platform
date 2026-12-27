from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.domain.exceptions import InvalidEntityError, InvalidSubscriptionError
from app.domain.models import (
    BillingCycle, Customer, CustomerTier, Subscription, SubscriptionStatus,
)

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
IST = timezone(timedelta(hours=5, minutes=30))


def make_customer(**overrides) -> Customer:
    values = dict(
        customer_id="cus-1",
        name="Acme",
        tier=CustomerTier.STARTER,
        created_at=NOW,
    )
    return Customer(**(values | overrides))


def make_sub(**overrides) -> Subscription:
    values = dict(
        subscription_id="sub-1",
        customer_id="cus-1",
        billing_cycle=BillingCycle.MONTHLY,
        amount=Decimal("100.00"),
        status=SubscriptionStatus.ACTIVE,
        start_date=date(2026, 1, 1),
    )
    return Subscription(**(values | overrides))


def test_valid_customer():
    assert make_customer().name == "Acme"


@pytest.mark.parametrize("overrides", [
    {"customer_id": "  "},
    {"name": ""},
    {"created_at": datetime(2026, 1, 1)},
    {"created_at": datetime(2026, 1, 1, tzinfo=IST)},
])
def test_invalid_customer(overrides):
    with pytest.raises(InvalidEntityError):
        make_customer(**overrides)


@pytest.mark.parametrize("cycle, amount, mrr, arr", [
    (BillingCycle.MONTHLY, "100.00", "100.00", "1200.00"),
    (BillingCycle.ANNUAL, "1000.00", "83.33", "1000.00"),
    (BillingCycle.ANNUAL, "100.38", "8.37", "100.38"),
])
def test_revenue(cycle, amount, mrr, arr):
    sub = make_sub(billing_cycle=cycle, amount=Decimal(amount))
    assert sub.mrr == Decimal(mrr)
    assert sub.arr == Decimal(arr)


@pytest.mark.parametrize("status", [
    SubscriptionStatus.TRIAL,
    SubscriptionStatus.PAUSED,
    SubscriptionStatus.CHURNED,
])
def test_non_active_has_no_revenue(status):
    sub = make_sub(status=status)
    assert sub.mrr == Decimal("0.00")
    assert sub.arr == Decimal("0.00")


@pytest.mark.parametrize("overrides", [
    {"amount": Decimal("-1")},
    {"amount": 99.95},
    {"amount": Decimal("NaN")},
    {"amount": Decimal("0")},
    {"end_date": date(2025, 12, 31)},
    {"subscription_id": ""},
])
def test_invalid_subscription(overrides):
    with pytest.raises(InvalidSubscriptionError):
        make_sub(**overrides)