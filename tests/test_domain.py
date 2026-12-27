from dataclasses import FrozenInstanceError
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.domain.exceptions import InvalidEntityError, InvalidSubscriptionError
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


def make_ticket(**overrides) -> SupportTicket:
    values = dict(
        ticket_id="tkt-1",
        customer_id="cus-1",
        priority=TicketPriority.P2,
        status=TicketStatus.OPEN,
        created_at=NOW,
    )
    return SupportTicket(**(values | overrides))


def make_metric(**overrides) -> UsageMetric:
    values = dict(
        customer_id="cus-1",
        metric_name="api_calls",
        value=100,
        recorded_at=NOW,
    )
    return UsageMetric(**(values | overrides))


@pytest.mark.parametrize("priority", list(TicketPriority))
def test_valid_ticket_priorities(priority):
    ticket = make_ticket(priority=priority)
    assert ticket.priority is priority


@pytest.mark.parametrize("status, resolved_at", [
    (TicketStatus.OPEN, None),
    (TicketStatus.IN_PROGRESS, None),
    (TicketStatus.RESOLVED, NOW),
    (TicketStatus.RESOLVED, NOW + timedelta(hours=2)),
    (TicketStatus.CLOSED, NOW + timedelta(hours=5)),
])
def test_valid_ticket_status_and_resolution(status, resolved_at):
    ticket = make_ticket(status=status, resolved_at=resolved_at)
    assert ticket.status is status
    assert ticket.resolved_at == resolved_at


@pytest.mark.parametrize("overrides", [
    {"ticket_id": ""},
    {"ticket_id": "   "},
    {"customer_id": ""},
    {"priority": "P1"},
    {"status": "open"},
    {"created_at": datetime(2026, 1, 1)},
    {"created_at": datetime(2026, 1, 1, tzinfo=IST)},
    {"status": TicketStatus.RESOLVED, "resolved_at": None},
    {"status": TicketStatus.CLOSED, "resolved_at": None},
    {"status": TicketStatus.OPEN, "resolved_at": NOW + timedelta(hours=1)},
    {"status": TicketStatus.IN_PROGRESS, "resolved_at": NOW + timedelta(hours=1)},
    {"status": TicketStatus.RESOLVED, "resolved_at": NOW - timedelta(minutes=1)},
    {"status": TicketStatus.RESOLVED, "resolved_at": datetime(2026, 1, 2)},
    {"status": TicketStatus.RESOLVED, "resolved_at": datetime(2026, 1, 2, tzinfo=IST)},
])
def test_invalid_ticket(overrides):
    with pytest.raises(InvalidEntityError):
        make_ticket(**overrides)


@pytest.mark.parametrize("status, resolved_at, as_of, expected_hours", [
    (TicketStatus.OPEN, None, NOW, 0.0),
    (TicketStatus.OPEN, None, NOW + timedelta(minutes=90), 1.5),
    (TicketStatus.IN_PROGRESS, None, NOW + timedelta(hours=3), 3.0),
    (TicketStatus.RESOLVED, NOW + timedelta(hours=2), NOW + timedelta(hours=10), 2.0),
    (TicketStatus.CLOSED, NOW + timedelta(hours=2), NOW + timedelta(hours=2), 2.0),
    (TicketStatus.RESOLVED, NOW + timedelta(hours=4), NOW + timedelta(hours=1), 1.0),
])
def test_ticket_age_hours(status, resolved_at, as_of, expected_hours):
    ticket = make_ticket(status=status, resolved_at=resolved_at)
    assert ticket.age_hours(as_of) == pytest.approx(expected_hours)


@pytest.mark.parametrize("as_of", [
    datetime(2026, 1, 2),
    datetime(2026, 1, 2, tzinfo=IST),
    NOW - timedelta(seconds=1),
])
def test_ticket_age_hours_invalid_as_of(as_of):
    ticket = make_ticket()
    with pytest.raises(InvalidEntityError):
        ticket.age_hours(as_of)


@pytest.mark.parametrize("value", [0, 42, Decimal("0.00"), Decimal("12.5")])
def test_valid_usage_metric(value):
    metric = make_metric(value=value)
    assert metric.value == value


def test_usage_metric_is_immutable():
    metric = make_metric()
    with pytest.raises(FrozenInstanceError):
        metric.value = 200  # type: ignore[misc]


@pytest.mark.parametrize("overrides", [
    {"customer_id": ""},
    {"customer_id": "  "},
    {"metric_name": ""},
    {"metric_name": "   "},
    {"value": True},
    {"value": False},
    {"value": 1.5},
    {"value": -1},
    {"value": Decimal("-0.01")},
    {"value": Decimal("NaN")},
    {"value": Decimal("Infinity")},
    {"value": Decimal("-Infinity")},
    {"recorded_at": datetime(2026, 1, 1)},
    {"recorded_at": datetime(2026, 1, 1, tzinfo=IST)},
])
def test_invalid_usage_metric(overrides):
    with pytest.raises(InvalidEntityError):
        make_metric(**overrides)
