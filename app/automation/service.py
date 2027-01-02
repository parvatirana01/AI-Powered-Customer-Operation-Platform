from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
import logging

from sqlalchemy.orm import Session, sessionmaker

from app.automation.models import (
    AutomationEvent,
    AutomationRecord,
    AutomationStatus,
)
from app.automation.notifiers import AlertNotifier
from app.automation.rules import evaluate_alert_events
from app.db.repositories import (
    list_customers,
    list_subscriptions,
    list_tickets,
    list_usage_metrics,
    record_automation_event,
    update_automation_status,
)
from app.domain.models import SupportTicket, _ensure_utc
from app.intelligence.engine import evaluate_portfolio

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class QueueAlertsResult:
    created_records: list[AutomationRecord]
    created_events: list[AutomationEvent]
    skipped_count: int


def evaluate_and_queue_alerts(
    db: Session,
    as_of: datetime,
    metric_name: str | None = None,
) -> QueueAlertsResult:
    """Evaluate portfolio health and record new alert events as PENDING (flush-only)."""
    _ensure_utc(as_of, "as_of")

    customers = list_customers(db)
    subscriptions = list_subscriptions(db)
    tickets = list_tickets(db)
    metrics = list_usage_metrics(db)

    tickets_by_customer: dict[str, list[SupportTicket]] = defaultdict(list)
    for ticket in tickets:
        tickets_by_customer[ticket.customer_id].append(ticket)

    reports = evaluate_portfolio(
        customers=customers,
        subscriptions=subscriptions,
        tickets=tickets,
        metrics=metrics,
        as_of=as_of,
        metric_name=metric_name,
    )

    created_records: list[AutomationRecord] = []
    created_events: list[AutomationEvent] = []
    skipped_count = 0

    for report in reports:
        events = evaluate_alert_events(
            report=report,
            tickets=tickets_by_customer.get(report.customer_id, ()),
            as_of=as_of,
        )
        for event in events:
            record, created = record_automation_event(
                db, event, status=AutomationStatus.PENDING
            )
            if created:
                created_records.append(record)
                created_events.append(event)
            else:
                skipped_count += 1

    return QueueAlertsResult(
        created_records=created_records,
        created_events=created_events,
        skipped_count=skipped_count,
    )


def dispatch_automation_events(
    session_factory: sessionmaker[Session],
    events: Sequence[AutomationEvent],
    notifier: AlertNotifier,
) -> dict[str, int]:
    """Dispatch queued alert events using a fresh DB session.

    Failures are isolated per event so one delivery error marks only that row
    FAILED while remaining alerts continue to be delivered.
    """
    if not events:
        return {"sent": 0, "failed": 0}

    sent = 0
    failed = 0
    with session_factory() as session:
        for event in events:
            try:
                notifier.send(event)
            except Exception:
                logger.exception(
                    "Failed to dispatch automation event dedupe_key=%s",
                    event.dedupe_key,
                )
                update_automation_status(
                    session, event.dedupe_key, AutomationStatus.FAILED
                )
                failed += 1
            else:
                update_automation_status(
                    session, event.dedupe_key, AutomationStatus.SENT
                )
                sent += 1
        session.commit()

    return {"sent": sent, "failed": failed}
