from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal

from app.domain.exceptions import InvalidEntityError
from app.domain.models import (
    Customer,
    Subscription,
    SubscriptionStatus,
    SupportTicket,
    TicketPriority,
    TicketStatus,
    UsageMetric,
    _ensure_non_empty,
    _ensure_utc,
)
from app.intelligence.models import ChurnRisk, HealthReport

BASE_SCORE = 100
MIN_SCORE = 0
MAX_SCORE = 100

# Risk bands aligned with Milestone 7 critical alert threshold (< 60).
LOW_RISK_THRESHOLD = 80
MEDIUM_RISK_THRESHOLD = 60

# Usage drop velocity thresholds and deductions (comparing two adjacent windows).
USAGE_DROP_SEVERE_PCT = -50.0
USAGE_DROP_SEVERE_PENALTY = 30
USAGE_DROP_MODERATE_PCT = -25.0
USAGE_DROP_MODERATE_PENALTY = 15

# Open support ticket pressure deductions.
OPEN_P1_PENALTY = 20
OPEN_P2_PENALTY = 5

# Active SLA breach threshold hours by priority and deduction per breached ticket.
SLA_HOURS_BY_PRIORITY: dict[TicketPriority, float] = {
    TicketPriority.P1: 4.0,
    TicketPriority.P2: 24.0,
    TicketPriority.P3: 72.0,
    TicketPriority.P4: 168.0,
}
SLA_BREACH_PENALTY = 15

# Subscription posture deductions when a customer has no active subscription.
CHURNED_ONLY_PENALTY = 45
PAUSED_ONLY_PENALTY = 25
NO_ACTIVE_SUB_PENALTY = 10

_OPEN_TICKET_STATUSES = {TicketStatus.OPEN, TicketStatus.IN_PROGRESS}
_RISK_SORT_ORDER: dict[ChurnRisk, int] = {
    ChurnRisk.CRITICAL: 0,
    ChurnRisk.MEDIUM: 1,
    ChurnRisk.LOW: 2,
}


def compute_active_mrr(subscriptions: Sequence[Subscription]) -> Decimal:
    """Return total MRR across active subscriptions, quantized via Subscription.mrr."""
    return sum((sub.mrr for sub in subscriptions), start=Decimal("0.00"))


def compute_usage_change_pct(
    metrics: Sequence[UsageMetric],
    as_of: datetime,
    window_days: int = 7,
    metric_name: str | None = None,
) -> float | None:
    """Compare usage in the latest window against the immediately preceding window.

    Uses half-open intervals so boundary events are never double-counted:
    - Previous window: (as_of - 2*window_days, as_of - window_days]
    - Current window:  (as_of - window_days, as_of]

    When `metric_name` is provided, only events matching that metric are aggregated.
    Returns None when there is no baseline activity (no prior events or zero total).
    Negative percentages indicate a drop in usage.
    """
    _ensure_utc(as_of, "as_of")
    if isinstance(window_days, bool) or not isinstance(window_days, int) or window_days <= 0:
        raise InvalidEntityError("window_days must be a positive integer")
    if metric_name is not None:
        _ensure_non_empty(metric_name, "metric_name")
        metrics = [m for m in metrics if m.metric_name == metric_name]

    window = timedelta(days=window_days)
    current_start = as_of - window
    previous_start = current_start - window

    previous_total = Decimal("0")
    current_total = Decimal("0")
    has_previous_event = False

    for metric in metrics:
        ts = metric.recorded_at
        value = Decimal(metric.value) if isinstance(metric.value, int) else metric.value
        if previous_start < ts <= current_start:
            previous_total += value
            has_previous_event = True
        elif current_start < ts <= as_of:
            current_total += value

    if not has_previous_event or previous_total == 0:
        return None

    change_pct = ((current_total - previous_total) / previous_total) * Decimal("100")
    return round(float(change_pct), 2)


def find_sla_breached_tickets(
    tickets: Sequence[SupportTicket],
    as_of: datetime,
) -> tuple[SupportTicket, ...]:
    """Return currently open/in-progress tickets exceeding their priority SLA.

    Design choice: only active (OPEN / IN_PROGRESS) tickets created on or before
    `as_of` count as live SLA breaches. Tickets already resolved or closed—even
    if they were resolved late—are excluded from live operational risk scoring.
    Results are sorted by ticket_id for deterministic ordering.
    """
    _ensure_utc(as_of, "as_of")

    breached = [
        ticket
        for ticket in tickets
        if ticket.status in _OPEN_TICKET_STATUSES
        and ticket.created_at <= as_of
        and ticket.age_hours(as_of) > SLA_HOURS_BY_PRIORITY[ticket.priority]
    ]
    return tuple(sorted(breached, key=lambda t: t.ticket_id))


def classify_churn_risk(score: int) -> ChurnRisk:
    """Classify a 0-100 health score into a ChurnRisk band."""
    if isinstance(score, bool) or not isinstance(score, int) or not (MIN_SCORE <= score <= MAX_SCORE):
        raise InvalidEntityError("score must be an int between 0 and 100")
    if score >= LOW_RISK_THRESHOLD:
        return ChurnRisk.LOW
    if score >= MEDIUM_RISK_THRESHOLD:
        return ChurnRisk.MEDIUM
    return ChurnRisk.CRITICAL


def evaluate_customer_health(
    customer: Customer,
    subscriptions: Sequence[Subscription],
    tickets: Sequence[SupportTicket],
    metrics: Sequence[UsageMetric],
    as_of: datetime,
    metric_name: str | None = None,
) -> HealthReport:
    """Evaluate a deterministic health report for a single customer at `as_of`.

    Records belonging to other customer_ids are strictly ignored.
    The score starts at 100, subtracts explicit rule deductions, and clamps to [0, 100].
    """
    _ensure_utc(as_of, "as_of")

    customer_subs = [s for s in subscriptions if s.customer_id == customer.customer_id]
    customer_tickets = [t for t in tickets if t.customer_id == customer.customer_id]
    customer_metrics = [m for m in metrics if m.customer_id == customer.customer_id]

    active_mrr = compute_active_mrr(customer_subs)
    usage_change_pct = compute_usage_change_pct(
        customer_metrics, as_of, metric_name=metric_name
    )
    breached_tickets = find_sla_breached_tickets(customer_tickets, as_of)
    breached_ids = tuple(ticket.ticket_id for ticket in breached_tickets)

    open_tickets = [
        ticket
        for ticket in customer_tickets
        if ticket.status in _OPEN_TICKET_STATUSES and ticket.created_at <= as_of
    ]
    open_p1_count = sum(1 for t in open_tickets if t.priority is TicketPriority.P1)
    open_p2_count = sum(1 for t in open_tickets if t.priority is TicketPriority.P2)

    score = BASE_SCORE
    reasons: list[str] = []

    # 1. Subscription posture penalty
    statuses = {sub.status for sub in customer_subs}
    if SubscriptionStatus.ACTIVE not in statuses:
        if SubscriptionStatus.PAUSED in statuses:
            score -= PAUSED_ONLY_PENALTY
            reasons.append(f"No active subscription; account paused (-{PAUSED_ONLY_PENALTY})")
        elif SubscriptionStatus.CHURNED in statuses:
            score -= CHURNED_ONLY_PENALTY
            reasons.append(f"No active subscription; account churned (-{CHURNED_ONLY_PENALTY})")
        else:
            score -= NO_ACTIVE_SUB_PENALTY
            reasons.append(f"No active paid subscription (-{NO_ACTIVE_SUB_PENALTY})")

    # 2. Usage velocity penalty
    if usage_change_pct is not None:
        if usage_change_pct <= USAGE_DROP_SEVERE_PCT:
            score -= USAGE_DROP_SEVERE_PENALTY
            reasons.append(
                f"Severe usage drop of {usage_change_pct:.2f}% (-{USAGE_DROP_SEVERE_PENALTY})"
            )
        elif usage_change_pct <= USAGE_DROP_MODERATE_PCT:
            score -= USAGE_DROP_MODERATE_PENALTY
            reasons.append(
                f"Moderate usage drop of {usage_change_pct:.2f}% (-{USAGE_DROP_MODERATE_PENALTY})"
            )

    # 3. Open P1 / P2 ticket pressure
    if open_p1_count > 0:
        deduction = open_p1_count * OPEN_P1_PENALTY
        score -= deduction
        reasons.append(f"{open_p1_count} open P1 ticket(s) (-{deduction})")
    if open_p2_count > 0:
        deduction = open_p2_count * OPEN_P2_PENALTY
        score -= deduction
        reasons.append(f"{open_p2_count} open P2 ticket(s) (-{deduction})")

    # 4. Active SLA breaches
    if breached_ids:
        deduction = len(breached_ids) * SLA_BREACH_PENALTY
        score -= deduction
        reasons.append(
            f"{len(breached_ids)} SLA-breached ticket(s): {', '.join(breached_ids)} (-{deduction})"
        )

    clamped_score = max(MIN_SCORE, min(MAX_SCORE, score))
    if not reasons:
        reasons.append("No active risk signals detected")

    return HealthReport(
        customer_id=customer.customer_id,
        as_of=as_of,
        score=clamped_score,
        churn_risk=classify_churn_risk(clamped_score),
        active_mrr=active_mrr,
        usage_change_pct=usage_change_pct,
        open_p1_count=open_p1_count,
        sla_breached_ticket_ids=breached_ids,
        reasons=tuple(reasons),
    )


def evaluate_portfolio(
    customers: Sequence[Customer],
    subscriptions: Sequence[Subscription],
    tickets: Sequence[SupportTicket],
    metrics: Sequence[UsageMetric],
    as_of: datetime,
    metric_name: str | None = None,
) -> list[HealthReport]:
    """Score every customer and sort by risk (CRITICAL->LOW), MRR desc, customer_id asc."""
    _ensure_utc(as_of, "as_of")

    reports = [
        evaluate_customer_health(
            customer=customer,
            subscriptions=subscriptions,
            tickets=tickets,
            metrics=metrics,
            as_of=as_of,
            metric_name=metric_name,
        )
        for customer in customers
    ]
    reports.sort(
        key=lambda report: (
            _RISK_SORT_ORDER[report.churn_risk],
            -report.active_mrr,
            report.customer_id,
        )
    )
    return reports
