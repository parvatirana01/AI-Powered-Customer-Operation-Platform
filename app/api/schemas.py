from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, field_serializer, field_validator

from app.domain.models import (
    BillingCycle,
    Customer,
    CustomerTier,
    Subscription,
    SubscriptionStatus,
)


def _format_decimal(value: Decimal) -> str:
    return str(Decimal(value).quantize(Decimal("0.01")))


class CustomerCreate(BaseModel):
    customer_id: str
    name: str
    tier: CustomerTier
    created_at: datetime


class CustomerResponse(BaseModel):
    customer_id: str
    name: str
    tier: CustomerTier
    created_at: datetime

    @classmethod
    def from_domain(cls, customer: Customer) -> "CustomerResponse":
        return cls(
            customer_id=customer.customer_id,
            name=customer.name,
            tier=customer.tier,
            created_at=customer.created_at,
        )


class SubscriptionCreate(BaseModel):
    subscription_id: str
    customer_id: str
    billing_cycle: BillingCycle
    amount: Decimal
    status: SubscriptionStatus
    start_date: date
    end_date: date | None = None

    @field_validator("amount", mode="before")
    @classmethod
    def reject_float_and_bool_amount(cls, value: Any) -> Any:
        if isinstance(value, (bool, float)):
            raise ValueError(
                "amount must be a decimal string or integer (raw float/bool rejected)"
            )
        return value


class SubscriptionResponse(BaseModel):
    subscription_id: str
    customer_id: str
    billing_cycle: BillingCycle
    amount: Decimal
    status: SubscriptionStatus
    start_date: date
    end_date: date | None
    mrr: Decimal
    arr: Decimal

    @field_serializer("amount", "mrr", "arr")
    def serialize_money(self, value: Decimal) -> str:
        return _format_decimal(value)

    @classmethod
    def from_domain(cls, subscription: Subscription) -> "SubscriptionResponse":
        return cls(
            subscription_id=subscription.subscription_id,
            customer_id=subscription.customer_id,
            billing_cycle=subscription.billing_cycle,
            amount=subscription.amount,
            status=subscription.status,
            start_date=subscription.start_date,
            end_date=subscription.end_date,
            mrr=subscription.mrr,
            arr=subscription.arr,
        )
