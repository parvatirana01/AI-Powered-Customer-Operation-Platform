from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.domain.exceptions import InvalidEntityError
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
from app.intelligence.cli import (
    build_sample_portfolio_reports,
    format_portfolio_summary,
)
from app.intelligence.engine import (
    classify_churn_risk,
    compute_active_mrr,
    compute_usage_change_pct,
    evaluate_customer_health,
    evaluate_portfolio,
    find_sla_breached_tickets,
)
from app.intelligence.models import ChurnRisk

AS_OF = datetime(2026, 4, 15, 12, 0, tzinfo=timezone.utc)
IST = timezone(timedelta(hours=5, minutes=30))


def _customer(customer_id: str = "cus-1") -> Customer:
    return Customer(
        customer_id=customer_id,
        name=f"Customer {customer_id}",
        tier=CustomerTier.GROWTH,
        created_at=AS_OF - timedelta(days=90),
    )


def _sub(
    subscription_id: str = "sub-1",
    customer_id: str = "cus-1",
    billing_cycle: BillingCycle = BillingCycle.MONTHLY,
    amount: str = "200.00",
    status: SubscriptionStatus = SubscriptionStatus.ACTIVE,
) -> Subscription:
    return Subscription(
        subscription_id=subscription_id,
        customer_id=customer_id,
        billing_cycle=billing_cycle,
        amount=Decimal(amount),
        status=status,
        start_date=date(2026, 1, 1),
    )


def _ticket(
    ticket_id: str = "tkt-1",
    customer_id: str = "cus-1",
    priority: TicketPriority = TicketPriority.P1,
    status: TicketStatus = TicketStatus.OPEN,
    hours_ago: float = 1.0,
    resolved_after_hours: float | None = None,
) -> SupportTicket:
    created_at = AS_OF - timedelta(hours=hours_ago)
    resolved_at = (
        created_at + timedelta(hours=resolved_after_hours)
        if resolved_after_hours is not None
        else None
    )
    return SupportTicket(
        ticket_id=ticket_id,
        customer_id=customer_id,
        priority=priority,
        status=status,
        created_at=created_at,
        resolved_at=resolved_at,
    )


def _metric(
    value: int | Decimal,
    days_ago: float,
    customer_id: str = "cus-1",
    metric_name: str = "api_calls",
) -> UsageMetric:
    return UsageMetric(
        customer_id=customer_id,
        metric_name=metric_name,
        value=value,
        recorded_at=AS_OF - timedelta(days=days_ago),
    )


def test_healthy_active_customer_scores_low_with_clean_reasons() -> None:
    report = evaluate_customer_health(
        customer=_customer(),
        subscriptions=[
            _sub(amount="500.00"),
            _sub(
                subscription_id="sub-2",
                billing_cycle=BillingCycle.ANNUAL,
                amount="1200.00",
            ),
        ],
        tickets=[],
        metrics=[
            _metric(100, days_ago=10),
            _metric(120, days_ago=3),
        ],
        as_of=AS_OF,
    )

    assert report.customer_id == "cus-1"
    assert report.as_of == AS_OF
    assert report.score == 100
    assert report.churn_risk is ChurnRisk.LOW
    assert report.active_mrr == Decimal("600.00")
    assert report.usage_change_pct == 20.0
    assert report.open_p1_count == 0
    assert report.sla_breached_ticket_ids == ()
    assert report.reasons == ("No active risk signals detected",)


def test_usage_change_pct_drop_zero_baseline_cold_start_and_boundary() -> None:
    # No metrics (cold start) -> None
    assert compute_usage_change_pct([], AS_OF) is None

    # Zero baseline -> None (no ZeroDivisionError)
    assert compute_usage_change_pct([_metric(0, days_ago=10), _metric(50, days_ago=2)], AS_OF) is None

    # Only current window events (no prior baseline) -> None
    assert compute_usage_change_pct([_metric(50, days_ago=2)], AS_OF) is None

    # Exact boundary event at as_of - 7 days belongs ONLY to previous window (no double-count)
    boundary_metrics = [
        _metric(100, days_ago=7),  # previous window: (14d ago, 7d ago]
        _metric(50, days_ago=0),   # current window:  (7d ago, as_of]
        _metric(999, days_ago=14), # outside both windows
    ]
    assert compute_usage_change_pct(boundary_metrics, AS_OF) == -50.0


def test_usage_drop_velocity_deductions_and_risk_bands() -> None:
    customer = _customer()
    subs = [_sub()]

    # Moderate drop (-30%): 100 - 15 = 85 -> LOW
    moderate = evaluate_customer_health(
        customer,
        subs,
        [],
        [_metric(100, days_ago=10), _metric(70, days_ago=2)],
        AS_OF,
    )
    assert moderate.usage_change_pct == -30.0
    assert moderate.score == 85
    assert moderate.churn_risk is ChurnRisk.LOW

    # Severe drop (-60%): 100 - 30 = 70 -> MEDIUM
    severe = evaluate_customer_health(
        customer,
        subs,
        [],
        [_metric(100, days_ago=10), _metric(40, days_ago=2)],
        AS_OF,
    )
    assert severe.usage_change_pct == -60.0
    assert severe.score == 70
    assert severe.churn_risk is ChurnRisk.MEDIUM


def test_sla_breach_detection_rules() -> None:
    breached_open_p1 = _ticket("tkt-breached", priority=TicketPriority.P1, hours_ago=5.0)
    within_sla_open_p1 = _ticket("tkt-ok-open", priority=TicketPriority.P1, hours_ago=4.0)
    resolved_on_time_p1 = _ticket(
        "tkt-resolved-ontime",
        priority=TicketPriority.P1,
        status=TicketStatus.RESOLVED,
        hours_ago=12.0,
        resolved_after_hours=2.0,
    )
    resolved_late_p1 = _ticket(
        "tkt-resolved-late",
        priority=TicketPriority.P1,
        status=TicketStatus.RESOLVED,
        hours_ago=12.0,
        resolved_after_hours=6.0,
    )

    breached = find_sla_breached_tickets(
        [resolved_late_p1, breached_open_p1, within_sla_open_p1, resolved_on_time_p1],
        AS_OF,
    )
    assert [t.ticket_id for t in breached] == ["tkt-breached"]


def test_cross_customer_isolation() -> None:
    target = _customer("cus-target")
    subs = [
        _sub("sub-target", customer_id="cus-target", amount="300.00"),
        _sub("sub-other", customer_id="cus-other", amount="9999.00"),
    ]
    tickets = [
        _ticket("tkt-other", customer_id="cus-other", priority=TicketPriority.P1, hours_ago=24.0),
    ]
    metrics = [
        _metric(100, days_ago=10, customer_id="cus-target"),
        _metric(100, days_ago=2, customer_id="cus-target"),
        _metric(1000, days_ago=10, customer_id="cus-other"),
        _metric(0, days_ago=2, customer_id="cus-other"),
    ]

    report = evaluate_customer_health(target, subs, tickets, metrics, AS_OF)

    assert report.score == 100
    assert report.churn_risk is ChurnRisk.LOW
    assert report.active_mrr == Decimal("300.00")
    assert report.usage_change_pct == 0.0
    assert report.open_p1_count == 0
    assert report.sla_breached_ticket_ids == ()


def test_score_clamped_at_zero() -> None:
    report = evaluate_customer_health(
        customer=_customer(),
        subscriptions=[_sub(status=SubscriptionStatus.CHURNED)],
        tickets=[
            _ticket("tkt-1", hours_ago=10.0),
            _ticket("tkt-2", hours_ago=10.0),
            _ticket("tkt-3", hours_ago=10.0),
        ],
        metrics=[
            _metric(100, days_ago=10),
            _metric(0, days_ago=2),
        ],
        as_of=AS_OF,
    )

    assert report.score == 0
    assert report.churn_risk is ChurnRisk.CRITICAL
    assert report.active_mrr == Decimal("0.00")
    assert report.open_p1_count == 3
    assert report.sla_breached_ticket_ids == ("tkt-1", "tkt-2", "tkt-3")


@pytest.mark.parametrize(
    "score, expected_risk",
    [
        (100, ChurnRisk.LOW),
        (80, ChurnRisk.LOW),
        (79, ChurnRisk.MEDIUM),
        (60, ChurnRisk.MEDIUM),
        (59, ChurnRisk.CRITICAL),
        (0, ChurnRisk.CRITICAL),
    ],
)
def test_classify_churn_risk_boundaries(score: int, expected_risk: ChurnRisk) -> None:
    assert classify_churn_risk(score) is expected_risk


def test_determinism_regardless_of_input_order() -> None:
    customer = _customer()
    sub_a = _sub("sub-a", amount="100.00")
    sub_b = _sub("sub-b", billing_cycle=BillingCycle.ANNUAL, amount="1200.00")
    tkt_a = _ticket("tkt-a", hours_ago=8.0)
    tkt_b = _ticket("tkt-b", hours_ago=6.0)
    m_prev = _metric(100, days_ago=10)
    m_curr = _metric(40, days_ago=2)

    report_1 = evaluate_customer_health(
        customer, [sub_a, sub_b], [tkt_b, tkt_a], [m_prev, m_curr], AS_OF
    )
    report_2 = evaluate_customer_health(
        customer, [sub_b, sub_a], [tkt_a, tkt_b], [m_curr, m_prev], AS_OF
    )

    assert report_1 == report_2
    assert report_1.sla_breached_ticket_ids == ("tkt-a", "tkt-b")


def test_compute_active_mrr_ignores_non_active_subscriptions() -> None:
    subs = [
        _sub("s1", amount="150.00", status=SubscriptionStatus.ACTIVE),
        _sub("s2", amount="500.00", status=SubscriptionStatus.PAUSED),
        _sub("s3", amount="300.00", status=SubscriptionStatus.CHURNED),
        _sub("s4", amount="0.00", status=SubscriptionStatus.TRIAL),
    ]
    assert compute_active_mrr(subs) == Decimal("150.00")


def test_non_utc_as_of_raises() -> None:
    naive = datetime(2026, 4, 15, 12, 0)
    non_utc = datetime(2026, 4, 15, 12, 0, tzinfo=IST)

    for bad_as_of in (naive, non_utc):
        with pytest.raises(InvalidEntityError):
            evaluate_customer_health(_customer(), [], [], [], bad_as_of)


def test_usage_change_pct_filters_by_metric_name() -> None:
    metrics = [
        # Huge spike in api_calls would hide the drop if unfiltered
        _metric(100, days_ago=10, metric_name="api_calls"),
        _metric(1000, days_ago=2, metric_name="api_calls"),
        # Severe drop in active_seats
        _metric(50, days_ago=10, metric_name="active_seats"),
        _metric(20, days_ago=2, metric_name="active_seats"),
    ]

    assert compute_usage_change_pct(metrics, AS_OF) > 0
    assert compute_usage_change_pct(metrics, AS_OF, metric_name="active_seats") == -60.0

    report = evaluate_customer_health(
        _customer(), [_sub()], [], metrics, AS_OF, metric_name="active_seats"
    )
    assert report.usage_change_pct == -60.0
    assert report.score == 70
    assert report.churn_risk is ChurnRisk.MEDIUM


def test_evaluate_portfolio_empty_customers() -> None:
    assert evaluate_portfolio([], [], [], [], AS_OF) == []

    with pytest.raises(InvalidEntityError):
        evaluate_portfolio([], [], [], [], datetime(2026, 4, 15, 12, 0))


def test_evaluate_portfolio_sorts_by_risk_mrr_desc_and_id() -> None:
    c_low_small = _customer("cus-low-small")
    c_low_big = _customer("cus-low-big")
    c_med_b = _customer("cus-med-b")
    c_med_a = _customer("cus-med-a")
    c_crit_low_mrr = _customer("cus-crit-low")
    c_crit_high_mrr = _customer("cus-crit-high")

    subs = [
        _sub("s1", "cus-low-small", amount="100.00"),
        _sub("s2", "cus-low-big", amount="900.00"),
        _sub("s3", "cus-med-b", amount="400.00"),
        _sub("s4", "cus-med-a", amount="400.00"),
        _sub("s5", "cus-crit-low", amount="200.00"),
        _sub("s6", "cus-crit-high", amount="1500.00"),
    ]
    tickets = [
        # CRITICAL (100 - 20 - 15 - 30 = 35) for both critical customers
        _ticket("t-c1", "cus-crit-low", hours_ago=8.0),
        _ticket("t-c2", "cus-crit-high", hours_ago=8.0),
    ]
    metrics = [
        # Severe drop for both critical customers
        _metric(100, days_ago=10, customer_id="cus-crit-low"),
        _metric(40, days_ago=2, customer_id="cus-crit-low"),
        _metric(100, days_ago=10, customer_id="cus-crit-high"),
        _metric(40, days_ago=2, customer_id="cus-crit-high"),
        # Severe drop (score 70 -> MEDIUM) for both medium customers with tied MRR
        _metric(100, days_ago=10, customer_id="cus-med-b"),
        _metric(40, days_ago=2, customer_id="cus-med-b"),
        _metric(100, days_ago=10, customer_id="cus-med-a"),
        _metric(40, days_ago=2, customer_id="cus-med-a"),
    ]

    reports = evaluate_portfolio(
        [c_low_small, c_med_b, c_crit_low_mrr, c_low_big, c_med_a, c_crit_high_mrr],
        subs,
        tickets,
        metrics,
        AS_OF,
    )

    assert [r.customer_id for r in reports] == [
        "cus-crit-high",
        "cus-crit-low",
        "cus-med-a",
        "cus-med-b",
        "cus-low-big",
        "cus-low-small",
    ]


def test_cli_summary_runs_end_to_end_on_sample_data() -> None:
    reports = build_sample_portfolio_reports()
    assert len(reports) == 6
    assert reports[0].churn_risk is ChurnRisk.CRITICAL
    assert reports[0].customer_id == "cus-101"

    table = format_portfolio_summary(reports)
    assert "CUSTOMER" in table
    assert "cus-101" in table
    assert "CRITICAL" in table
    assert "$1,000.00" in table
