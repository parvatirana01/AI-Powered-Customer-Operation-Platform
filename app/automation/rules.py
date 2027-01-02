from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal

from app.automation.models import AutomationEvent
from app.domain.models import (
    SupportTicket,
    TicketPriority,
    _ensure_non_empty,
    _ensure_utc,
)
from app.intelligence.engine import (
    MEDIUM_RISK_THRESHOLD,
    find_sla_breached_tickets,
)
from app.intelligence.models import HealthReport

HEALTH_CRITICAL_ACTION = "health_critical_alert"
P1_SLA_BREACH_ACTION = "p1_sla_breach_alert"


def build_health_dedupe_key(customer_id: str, as_of: datetime) -> str:
    """Bucket critical health alerts to one alert per customer per UTC day."""
    _ensure_non_empty(customer_id, "customer_id")
    _ensure_utc(as_of, "as_of")
    return f"health_critical:{customer_id}:{as_of.date().isoformat()}"


def build_p1_breach_dedupe_key(customer_id: str, ticket_id: str) -> str:
    """Deduplicate P1 SLA breach alerts per ticket across its entire lifetime."""
    _ensure_non_empty(customer_id, "customer_id")
    _ensure_non_empty(ticket_id, "ticket_id")
    return f"p1_sla_breach:{customer_id}:{ticket_id}"


def _format_money(value: Decimal) -> str:
    return str(Decimal(value).quantize(Decimal("0.01")))


def evaluate_alert_events(
    report: HealthReport,
    tickets: Sequence[SupportTicket],
    as_of: datetime,
) -> list[AutomationEvent]:
    """Evaluate pure, deterministic alert events for a single customer.

    - Triggers `health_critical_alert` when `report.score < MEDIUM_RISK_THRESHOLD` (60).
    - Triggers one `p1_sla_breach_alert` per currently open/in-progress P1 ticket
      belonging to `report.customer_id` that exceeds its SLA at `as_of`.
    - Ordering is deterministic: health alert first (if any), then P1 alerts sorted
      by `ticket_id`.
    """
    _ensure_utc(as_of, "as_of")

    events: list[AutomationEvent] = []
    active_mrr_str = _format_money(report.active_mrr)

    if report.score < MEDIUM_RISK_THRESHOLD:
        events.append(
            AutomationEvent(
                customer_id=report.customer_id,
                action_type=HEALTH_CRITICAL_ACTION,
                dedupe_key=build_health_dedupe_key(report.customer_id, as_of),
                payload={
                    "score": report.score,
                    "churn_risk": report.churn_risk.value,
                    "active_mrr": active_mrr_str,
                    "open_p1_count": report.open_p1_count,
                    "reasons": list(report.reasons),
                },
                created_at=as_of,
            )
        )

    customer_tickets = [t for t in tickets if t.customer_id == report.customer_id]
    breached_p1s = [
        ticket
        for ticket in find_sla_breached_tickets(customer_tickets, as_of)
        if ticket.priority is TicketPriority.P1
    ]
    for ticket in breached_p1s:
        events.append(
            AutomationEvent(
                customer_id=report.customer_id,
                action_type=P1_SLA_BREACH_ACTION,
                dedupe_key=build_p1_breach_dedupe_key(
                    report.customer_id, ticket.ticket_id
                ),
                payload={
                    "ticket_id": ticket.ticket_id,
                    "priority": ticket.priority.value,
                    "status": ticket.status.value,
                    "age_hours": round(ticket.age_hours(as_of), 2),
                    "active_mrr": active_mrr_str,
                },
                created_at=as_of,
            )
        )

    return events
