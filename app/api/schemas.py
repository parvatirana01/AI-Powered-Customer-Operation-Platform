from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, field_serializer, field_validator

from app.ai.models import AskAnswer, CustomerBrief, GenerationMode
from app.automation.models import AutomationRecord, AutomationStatus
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


def _format_decimal(value: Decimal) -> str:
    return str(Decimal(value).quantize(Decimal("0.01")))


def _format_metric_value(value: Decimal | int) -> str:
    if isinstance(value, int):
        return str(value)
    return format(value.normalize(), "f")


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


class TicketCreate(BaseModel):
    ticket_id: str
    customer_id: str
    priority: TicketPriority
    status: TicketStatus
    created_at: datetime
    resolved_at: datetime | None = None


class TicketResponse(BaseModel):
    ticket_id: str
    customer_id: str
    priority: TicketPriority
    status: TicketStatus
    created_at: datetime
    resolved_at: datetime | None

    @classmethod
    def from_domain(cls, ticket: SupportTicket) -> "TicketResponse":
        return cls(
            ticket_id=ticket.ticket_id,
            customer_id=ticket.customer_id,
            priority=ticket.priority,
            status=ticket.status,
            created_at=ticket.created_at,
            resolved_at=ticket.resolved_at,
        )


class UsageMetricCreate(BaseModel):
    customer_id: str
    metric_name: str
    value: Decimal | int
    recorded_at: datetime

    @field_validator("value", mode="before")
    @classmethod
    def reject_float_and_bool_value(cls, value: Any) -> Any:
        if isinstance(value, (bool, float)):
            raise ValueError(
                "value must be a decimal string or integer (raw float/bool rejected)"
            )
        return value


class UsageMetricResponse(BaseModel):
    customer_id: str
    metric_name: str
    value: Decimal | int
    recorded_at: datetime

    @field_serializer("value")
    def serialize_value(self, value: Decimal | int) -> str:
        return _format_metric_value(value)

    @classmethod
    def from_domain(cls, metric: UsageMetric) -> "UsageMetricResponse":
        return cls(
            customer_id=metric.customer_id,
            metric_name=metric.metric_name,
            value=metric.value,
            recorded_at=metric.recorded_at,
        )


class HealthReportResponse(BaseModel):
    customer_id: str
    as_of: datetime
    score: int
    churn_risk: ChurnRisk
    active_mrr: Decimal
    usage_change_pct: float | None
    open_p1_count: int
    sla_breached_ticket_ids: list[str]
    reasons: list[str]

    @field_serializer("active_mrr")
    def serialize_mrr(self, value: Decimal) -> str:
        return _format_decimal(value)

    @classmethod
    def from_domain(cls, report: HealthReport) -> "HealthReportResponse":
        return cls(
            customer_id=report.customer_id,
            as_of=report.as_of,
            score=report.score,
            churn_risk=report.churn_risk,
            active_mrr=report.active_mrr,
            usage_change_pct=report.usage_change_pct,
            open_p1_count=report.open_p1_count,
            sla_breached_ticket_ids=list(report.sla_breached_ticket_ids),
            reasons=list(report.reasons),
        )


class HealthSnapshotSaveResponse(BaseModel):
    created: bool
    report: HealthReportResponse


class AutomationLogResponse(BaseModel):
    id: int
    customer_id: str
    dedupe_key: str
    action_type: str
    status: AutomationStatus
    payload: dict[str, Any]
    created_at: datetime

    @classmethod
    def from_domain(cls, record: AutomationRecord) -> "AutomationLogResponse":
        return cls(
            id=record.id,
            customer_id=record.customer_id,
            dedupe_key=record.dedupe_key,
            action_type=record.action_type,
            status=record.status,
            payload=record.payload,
            created_at=record.created_at,
        )


class AutomationEvaluateResponse(BaseModel):
    queued_count: int
    skipped_count: int
    events: list[AutomationLogResponse]


class AskRequest(BaseModel):
    customer_id: str
    question: str
    as_of: datetime | None = None
    metric_name: str | None = None

    @field_validator("customer_id", mode="before")
    @classmethod
    def strip_customer_id(cls, value: Any) -> Any:
        if not isinstance(value, str):
            raise ValueError("customer_id must be a string")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("customer_id must not be blank")
        return cleaned

    @field_validator("question", mode="before")
    @classmethod
    def strip_and_bound_question(cls, value: Any) -> Any:
        if not isinstance(value, str):
            raise ValueError("question must be a string")
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("question must not be blank")
        if len(cleaned) > 1000:
            raise ValueError("question must be at most 1000 characters")
        return cleaned


class AskResponse(BaseModel):
    customer_id: str
    question: str
    answer: str
    key_metrics: dict[str, str]
    sources: list[str]
    mode: GenerationMode
    fallback_reason: str | None

    @classmethod
    def from_domain(cls, answer: AskAnswer) -> "AskResponse":
        return cls(
            customer_id=answer.customer_id,
            question=answer.question,
            answer=answer.answer,
            key_metrics=answer.key_metrics,
            sources=list(answer.sources),
            mode=answer.mode,
            fallback_reason=answer.fallback_reason,
        )


class CustomerBriefResponse(BaseModel):
    customer_id: str
    executive_summary: str
    risk_highlights: list[str]
    recommended_actions: list[str]
    key_metrics: dict[str, str]
    sources: list[str]
    mode: GenerationMode
    fallback_reason: str | None

    @classmethod
    def from_domain(cls, brief: CustomerBrief) -> "CustomerBriefResponse":
        return cls(
            customer_id=brief.customer_id,
            executive_summary=brief.executive_summary,
            risk_highlights=list(brief.risk_highlights),
            recommended_actions=list(brief.recommended_actions),
            key_metrics=brief.key_metrics,
            sources=list(brief.sources),
            mode=brief.mode,
            fallback_reason=brief.fallback_reason,
        )
