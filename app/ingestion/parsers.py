from collections.abc import Mapping
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from app.domain.models import (
    BillingCycle,
    Customer,
    CustomerTier,
    Subscription,
    SubscriptionStatus,
)


def _extract_str(raw: Mapping[str, Any], field_name: str) -> str:
    value = raw.get(field_name)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string")
    return value.strip()


def _parse_amount(value: Any) -> Decimal:
    """Parse a monetary amount strictly without passing raw floats to Decimal."""
    if isinstance(value, bool):
        raise ValueError("amount must be a decimal string or integer (not bool)")
    if isinstance(value, float):
        raise ValueError(
            "amount must be a decimal string or integer (raw float rejected)"
        )
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("amount is required")
        try:
            return Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"invalid decimal amount: {cleaned!r}") from exc
    raise ValueError("amount must be a decimal string or integer")


def _extract_id(raw: Mapping[str, Any], field_name: str) -> str:
    value = raw.get(field_name)
    if isinstance(value, str):
        return value.strip()
    return ""


def _parse_customer(raw: Mapping[str, Any]) -> Customer:
    """Parse and validate a Customer from a raw CSV/JSON mapping."""
    customer_id = _extract_str(raw, "customer_id")
    name = _extract_str(raw, "name")
    tier_raw = _extract_str(raw, "tier")
    created_at_raw = _extract_str(raw, "created_at")

    tier = CustomerTier(tier_raw.lower())
    created_at = datetime.fromisoformat(created_at_raw)
    return Customer(
        customer_id=customer_id,
        name=name,
        tier=tier,
        created_at=created_at,
    )


def _parse_subscription(raw: Mapping[str, Any]) -> Subscription:
    """Parse and validate a Subscription from a raw CSV/JSON mapping."""
    subscription_id = _extract_str(raw, "subscription_id")
    customer_id = _extract_str(raw, "customer_id")
    billing_cycle_raw = _extract_str(raw, "billing_cycle")
    status_raw = _extract_str(raw, "status")
    start_date_raw = _extract_str(raw, "start_date")
    end_date_raw = _extract_str(raw, "end_date")

    billing_cycle = BillingCycle(billing_cycle_raw.lower())
    status = SubscriptionStatus(status_raw.lower())
    amount = _parse_amount(raw.get("amount"))
    start_date = date.fromisoformat(start_date_raw)
    end_date = date.fromisoformat(end_date_raw) if end_date_raw else None

    return Subscription(
        subscription_id=subscription_id,
        customer_id=customer_id,
        billing_cycle=billing_cycle,
        amount=amount,
        status=status,
        start_date=start_date,
        end_date=end_date,
    )


def _serialize_customer(customer: Customer) -> dict[str, str]:
    return {
        "customer_id": customer.customer_id,
        "name": customer.name,
        "tier": customer.tier.value,
        "created_at": customer.created_at.astimezone(timezone.utc).isoformat(),
    }


def _serialize_subscription(subscription: Subscription) -> dict[str, str]:
    return {
        "subscription_id": subscription.subscription_id,
        "customer_id": subscription.customer_id,
        "billing_cycle": subscription.billing_cycle.value,
        "amount": str(subscription.amount),
        "status": subscription.status.value,
        "start_date": subscription.start_date.isoformat(),
        "end_date": (
            subscription.end_date.isoformat()
            if subscription.end_date is not None
            else ""
        ),
    }
