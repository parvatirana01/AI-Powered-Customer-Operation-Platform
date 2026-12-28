from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.domain.models import (
    SupportTicket,
    TicketPriority,
    TicketStatus,
    UsageMetric,
)
from app.ingestion.csv_io import import_customers_csv, import_subscriptions_csv
from app.intelligence.engine import evaluate_portfolio
from app.intelligence.models import HealthReport

DEFAULT_AS_OF = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def _sample_tickets(as_of: datetime) -> list[SupportTicket]:
    return [
        SupportTicket(
            ticket_id="tkt-901",
            customer_id="cus-101",
            priority=TicketPriority.P1,
            status=TicketStatus.OPEN,
            created_at=as_of - timedelta(hours=6),
        ),
        SupportTicket(
            ticket_id="tkt-902",
            customer_id="cus-102",
            priority=TicketPriority.P1,
            status=TicketStatus.IN_PROGRESS,
            created_at=as_of - timedelta(hours=2),
        ),
        SupportTicket(
            ticket_id="tkt-903",
            customer_id="cus-104",
            priority=TicketPriority.P3,
            status=TicketStatus.RESOLVED,
            created_at=as_of - timedelta(hours=24),
            resolved_at=as_of - timedelta(hours=12),
        ),
    ]


def _sample_metrics(as_of: datetime) -> list[UsageMetric]:
    return [
        # cus-101: severe drop (-60%)
        UsageMetric("cus-101", "active_seats", 100, as_of - timedelta(days=10)),
        UsageMetric("cus-101", "active_seats", 40, as_of - timedelta(days=2)),
        # cus-102: moderate drop (-30%)
        UsageMetric("cus-102", "active_seats", 100, as_of - timedelta(days=10)),
        UsageMetric("cus-102", "active_seats", 70, as_of - timedelta(days=2)),
        # cus-104: healthy growth (+25%)
        UsageMetric("cus-104", "active_seats", 40, as_of - timedelta(days=10)),
        UsageMetric("cus-104", "active_seats", 50, as_of - timedelta(days=2)),
        # cus-105: severe drop (-80%)
        UsageMetric("cus-105", "active_seats", 50, as_of - timedelta(days=10)),
        UsageMetric("cus-105", "active_seats", 10, as_of - timedelta(days=2)),
    ]


def format_portfolio_summary(reports: Sequence[HealthReport]) -> str:
    """Format health reports into an aligned terminal table."""
    lines = [
        f"{'CUSTOMER':<10} {'SCORE':>5}  {'RISK':<8} {'MRR':>10}  TOP REASON",
        "-" * 78,
    ]
    for report in reports:
        top_reason = report.reasons[0] if report.reasons else ""
        mrr = f"${report.active_mrr:,.2f}"
        lines.append(
            f"{report.customer_id:<10} {report.score:>5}  "
            f"{report.churn_risk.value.upper():<8} {mrr:>10}  "
            f"{top_reason}"
        )
    return "\n".join(lines)


def build_sample_portfolio_reports(
    as_of: datetime = DEFAULT_AS_OF,
    data_dir: Path = DATA_DIR,
) -> list[HealthReport]:
    """Load sample CSVs, attach sample tickets/metrics, and score the portfolio."""
    customers_result = import_customers_csv(data_dir / "sample_customers.csv")
    subscriptions_result = import_subscriptions_csv(
        data_dir / "sample_subscriptions.csv"
    )
    if customers_result.errors or subscriptions_result.errors:
        raise ValueError("Sample CSV files contain validation errors")

    return evaluate_portfolio(
        customers=customers_result.records,
        subscriptions=subscriptions_result.records,
        tickets=_sample_tickets(as_of),
        metrics=_sample_metrics(as_of),
        as_of=as_of,
    )


def main() -> None:
    reports = build_sample_portfolio_reports()
    print(f"Portfolio Health Summary (as of {DEFAULT_AS_OF.isoformat()})")
    print()
    print(format_portfolio_summary(reports))


if __name__ == "__main__":
    main()
