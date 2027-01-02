from datetime import datetime
from decimal import Decimal
import json

from sqlalchemy.orm import Session

from app.ai.models import CustomerContext
from app.db.repositories import (
    get_customer,
    list_automation_logs,
    list_subscriptions,
    list_tickets,
    list_usage_metrics,
)
from app.domain.models import _ensure_utc
from app.intelligence.engine import evaluate_customer_health

MAX_TICKETS = 10
MAX_USAGE_METRICS = 20
MAX_AUTOMATION_LOGS = 10


def _money_str(value: Decimal) -> str:
    return str(Decimal(value).quantize(Decimal("0.01")))


def _metric_value_str(value: Decimal | int) -> str:
    if isinstance(value, int):
        return str(value)
    return format(value.normalize(), "f")


def build_customer_context(
    db: Session,
    customer_id: str,
    as_of: datetime,
    metric_name: str | None = None,
) -> CustomerContext | None:
    """Assemble a bounded, deterministic CustomerContext from the database.

    Returns None if the customer does not exist. Validates that `as_of` is UTC-aware.
    """
    _ensure_utc(as_of, "as_of")

    customer = get_customer(db, customer_id)
    if customer is None:
        return None

    subscriptions = list_subscriptions(db, customer_id=customer_id)
    tickets = list_tickets(db, customer_id=customer_id)
    metrics = list_usage_metrics(db, customer_id=customer_id)
    alerts = list_automation_logs(db, customer_id=customer_id)

    health = evaluate_customer_health(
        customer=customer,
        subscriptions=subscriptions,
        tickets=tickets,
        metrics=metrics,
        as_of=as_of,
        metric_name=metric_name,
    )
    total_arr = sum((sub.arr for sub in subscriptions), start=Decimal("0.00"))

    # Keep the newest records deterministically within prompt bounds.
    recent_tickets = tuple(
        sorted(
            tickets,
            key=lambda t: (t.created_at, t.ticket_id),
            reverse=True,
        )[:MAX_TICKETS]
    )
    recent_metrics = tuple(
        sorted(
            metrics,
            key=lambda m: (m.recorded_at, m.metric_name, _metric_value_str(m.value)),
            reverse=True,
        )[:MAX_USAGE_METRICS]
    )
    recent_alerts = tuple(
        sorted(
            alerts,
            key=lambda a: (a.created_at, a.id),
            reverse=True,
        )[:MAX_AUTOMATION_LOGS]
    )

    raw_sources: list[str] = [
        f"customer:{customer.customer_id}",
        f"health:{customer.customer_id}:{as_of.date().isoformat()}",
    ]
    raw_sources.extend(f"subscription:{sub.subscription_id}" for sub in subscriptions)
    raw_sources.extend(f"ticket:{ticket.ticket_id}" for ticket in recent_tickets)
    raw_sources.extend(
        f"usage_metric:{metric.metric_name}" for metric in recent_metrics
    )
    raw_sources.extend(f"automation_log:{alert.id}" for alert in recent_alerts)
    sources = tuple(dict.fromkeys(raw_sources))

    return CustomerContext(
        customer=customer,
        health=health,
        total_arr=total_arr,
        subscriptions=tuple(subscriptions),
        recent_tickets=recent_tickets,
        recent_metrics=recent_metrics,
        recent_alerts=recent_alerts,
        sources=sources,
    )


def serialize_context_for_prompt(context: CustomerContext) -> str:
    """Serialize a CustomerContext into deterministic JSON safe for LLM prompts."""
    payload = {
        "customer": {
            "customer_id": context.customer.customer_id,
            "name": context.customer.name,
            "tier": context.customer.tier.value,
            "created_at": context.customer.created_at.isoformat(),
        },
        "health": {
            "as_of": context.health.as_of.isoformat(),
            "score": context.health.score,
            "churn_risk": context.health.churn_risk.value,
            "active_mrr": _money_str(context.health.active_mrr),
            "total_arr": _money_str(context.total_arr),
            "usage_change_pct": context.health.usage_change_pct,
            "open_p1_count": context.health.open_p1_count,
            "sla_breached_ticket_ids": list(context.health.sla_breached_ticket_ids),
            "reasons": list(context.health.reasons),
        },
        "subscriptions": [
            {
                "subscription_id": sub.subscription_id,
                "billing_cycle": sub.billing_cycle.value,
                "amount": _money_str(sub.amount),
                "status": sub.status.value,
                "start_date": sub.start_date.isoformat(),
                "end_date": (
                    sub.end_date.isoformat() if sub.end_date is not None else None
                ),
                "mrr": _money_str(sub.mrr),
                "arr": _money_str(sub.arr),
            }
            for sub in context.subscriptions
        ],
        "recent_tickets": [
            {
                "ticket_id": ticket.ticket_id,
                "priority": ticket.priority.value,
                "status": ticket.status.value,
                "created_at": ticket.created_at.isoformat(),
                "resolved_at": (
                    ticket.resolved_at.isoformat()
                    if ticket.resolved_at is not None
                    else None
                ),
            }
            for ticket in context.recent_tickets
        ],
        "recent_metrics": [
            {
                "metric_name": metric.metric_name,
                "value": _metric_value_str(metric.value),
                "recorded_at": metric.recorded_at.isoformat(),
            }
            for metric in context.recent_metrics
        ],
        "recent_alerts": [
            {
                "id": alert.id,
                "action_type": alert.action_type,
                "status": alert.status.value,
                "dedupe_key": alert.dedupe_key,
                "created_at": alert.created_at.isoformat(),
            }
            for alert in context.recent_alerts
        ],
        "sources": list(context.sources),
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)
