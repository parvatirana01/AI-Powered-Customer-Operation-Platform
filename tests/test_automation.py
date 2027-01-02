from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json

import pytest
from sqlalchemy.orm import Session

from app.automation.models import AutomationEvent, AutomationStatus
from app.automation.rules import (
    HEALTH_CRITICAL_ACTION,
    P1_SLA_BREACH_ACTION,
    build_health_dedupe_key,
    build_p1_breach_dedupe_key,
    evaluate_alert_events,
)
from app.db.models import Base
from app.db.repositories import (
    list_automation_logs,
    record_automation_event,
    save_customer,
    update_automation_status,
)
from app.db.session import create_db_engine
from app.domain.exceptions import InvalidEntityError
from app.domain.models import (
    Customer,
    CustomerTier,
    SupportTicket,
    TicketPriority,
    TicketStatus,
)
from app.intelligence.models import ChurnRisk, HealthReport

AS_OF = datetime(2026, 4, 15, 12, 0, tzinfo=timezone.utc)
IST = timezone(timedelta(hours=5, minutes=30))


@pytest.fixture()
def session() -> Session:
    db_engine = create_db_engine("sqlite:///:memory:")
    Base.metadata.create_all(db_engine)
    with Session(db_engine) as db_session:
        yield db_session
    db_engine.dispose()


def _seed_customer(session: Session, customer_id: str = "cus-1") -> Customer:
    customer = Customer(
        customer_id=customer_id,
        name=f"Customer {customer_id}",
        tier=CustomerTier.ENTERPRISE,
        created_at=AS_OF - timedelta(days=90),
    )
    save_customer(session, customer)
    session.flush()
    return customer


def _report(
    customer_id: str = "cus-1",
    score: int = 50,
    churn_risk: ChurnRisk = ChurnRisk.CRITICAL,
    active_mrr: str = "1250.00",
    open_p1_count: int = 1,
    sla_breached_ticket_ids: tuple[str, ...] = (),
    reasons: tuple[str, ...] = ("Severe usage drop (-60%)",),
) -> HealthReport:
    return HealthReport(
        customer_id=customer_id,
        as_of=AS_OF,
        score=score,
        churn_risk=churn_risk,
        active_mrr=Decimal(active_mrr),
        usage_change_pct=-60.0,
        open_p1_count=open_p1_count,
        sla_breached_ticket_ids=sla_breached_ticket_ids,
        reasons=reasons,
    )


def _ticket(
    ticket_id: str,
    customer_id: str = "cus-1",
    priority: TicketPriority = TicketPriority.P1,
    status: TicketStatus = TicketStatus.OPEN,
    hours_ago: float = 6.0,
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


def test_health_alert_boundary_59_triggers_60_does_not() -> None:
    events_60 = evaluate_alert_events(
        _report(score=60, churn_risk=ChurnRisk.MEDIUM), [], AS_OF
    )
    assert events_60 == []

    events_59 = evaluate_alert_events(
        _report(score=59, churn_risk=ChurnRisk.CRITICAL), [], AS_OF
    )
    assert len(events_59) == 1
    assert events_59[0].action_type == HEALTH_CRITICAL_ACTION
    assert events_59[0].payload["score"] == 59


def test_p1_breach_triggers_only_for_open_p1_of_matching_customer() -> None:
    tickets = [
        _ticket("tkt-p1-open-breach", priority=TicketPriority.P1, hours_ago=6.0),
        _ticket("tkt-p1-in-prog-breach", priority=TicketPriority.P1, status=TicketStatus.IN_PROGRESS, hours_ago=5.0),
        _ticket("tkt-p1-within-sla", priority=TicketPriority.P1, hours_ago=4.0),
        _ticket(
            "tkt-p1-resolved-late",
            priority=TicketPriority.P1,
            status=TicketStatus.RESOLVED,
            hours_ago=12.0,
            resolved_after_hours=8.0,
        ),
        _ticket("tkt-p2-breach", priority=TicketPriority.P2, hours_ago=48.0),
        _ticket("tkt-p3-breach", priority=TicketPriority.P3, hours_ago=100.0),
        _ticket("tkt-p4-breach", priority=TicketPriority.P4, hours_ago=200.0),
        _ticket("tkt-other-customer", customer_id="cus-2", priority=TicketPriority.P1, hours_ago=10.0),
    ]
    report = _report(score=80, churn_risk=ChurnRisk.LOW)

    events = evaluate_alert_events(report, tickets, AS_OF)

    assert [e.action_type for e in events] == [
        P1_SLA_BREACH_ACTION,
        P1_SLA_BREACH_ACTION,
    ]
    assert [e.payload["ticket_id"] for e in events] == [
        "tkt-p1-in-prog-breach",
        "tkt-p1-open-breach",
    ]


def test_dedupe_key_formats_and_date_bucketing() -> None:
    same_day_later = AS_OF + timedelta(hours=6)
    next_day = AS_OF + timedelta(days=1)

    key_1 = build_health_dedupe_key("cus-1", AS_OF)
    key_same_day = build_health_dedupe_key("cus-1", same_day_later)
    key_next_day = build_health_dedupe_key("cus-1", next_day)

    assert key_1 == "health_critical:cus-1:2026-04-15"
    assert key_1 == key_same_day
    assert key_next_day == "health_critical:cus-1:2026-04-16"

    p1_key = build_p1_breach_dedupe_key("cus-1", "tkt-99")
    assert p1_key == "p1_sla_breach:cus-1:tkt-99"

    # Same breached P1 ticket produces the identical dedupe_key on different days
    tkt = _ticket("tkt-99", hours_ago=6.0)
    day_1_events = evaluate_alert_events(
        _report(score=85, churn_risk=ChurnRisk.LOW), [tkt], AS_OF
    )
    day_2_events = evaluate_alert_events(
        _report(score=85, churn_risk=ChurnRisk.LOW), [tkt], next_day
    )
    assert day_1_events[0].dedupe_key == day_2_events[0].dedupe_key == p1_key


def test_evaluate_alert_events_is_deterministic() -> None:
    report = _report(score=40, churn_risk=ChurnRisk.CRITICAL)
    tkt_a = _ticket("tkt-a", hours_ago=8.0)
    tkt_b = _ticket("tkt-b", hours_ago=6.0)

    events_1 = evaluate_alert_events(report, [tkt_b, tkt_a], AS_OF)
    events_2 = evaluate_alert_events(report, [tkt_a, tkt_b], AS_OF)

    assert events_1 == events_2
    assert [e.action_type for e in events_1] == [
        HEALTH_CRITICAL_ACTION,
        P1_SLA_BREACH_ACTION,
        P1_SLA_BREACH_ACTION,
    ]
    assert [e.payload["ticket_id"] for e in events_1[1:]] == ["tkt-a", "tkt-b"]


@pytest.mark.parametrize(
    "bad_as_of",
    [
        datetime(2026, 4, 15, 12, 0),
        datetime(2026, 4, 15, 12, 0, tzinfo=IST),
    ],
)
def test_evaluate_alert_events_rejects_non_utc_as_of(bad_as_of: datetime) -> None:
    with pytest.raises(InvalidEntityError):
        evaluate_alert_events(_report(), [], bad_as_of)


def test_automation_event_payload_is_json_serializable() -> None:
    events = evaluate_alert_events(
        _report(score=35, active_mrr="999.95"),
        [_ticket("tkt-1", hours_ago=7.5)],
        AS_OF,
    )
    assert len(events) == 2
    for event in events:
        encoded = json.dumps(event.payload)
        decoded = json.loads(encoded)
        assert decoded["active_mrr"] == "999.95"
        assert isinstance(decoded["active_mrr"], str)


@pytest.mark.parametrize(
    "overrides",
    [
        {"customer_id": "  "},
        {"action_type": ""},
        {"dedupe_key": "   "},
        {"payload": ["not", "a", "dict"]},
        {"created_at": datetime(2026, 4, 15, 12, 0)},
    ],
)
def test_automation_event_validation(overrides: dict[str, object]) -> None:
    values: dict[str, object] = {
        "customer_id": "cus-1",
        "action_type": HEALTH_CRITICAL_ACTION,
        "dedupe_key": "health_critical:cus-1:2026-04-15",
        "payload": {"score": 40},
        "created_at": AS_OF,
    }
    values.update(overrides)
    with pytest.raises(InvalidEntityError):
        AutomationEvent(**values)  # type: ignore[arg-type]


def test_record_automation_event_is_idempotent(session: Session) -> None:
    _seed_customer(session, "cus-1")
    event = AutomationEvent(
        customer_id="cus-1",
        action_type=HEALTH_CRITICAL_ACTION,
        dedupe_key="health_critical:cus-1:2026-04-15",
        payload={"score": 35, "active_mrr": "1250.00"},
        created_at=AS_OF,
    )

    rec_1, created_1 = record_automation_event(session, event)
    rec_2, created_2 = record_automation_event(session, event)
    session.commit()

    assert created_1 is True
    assert created_2 is False
    assert rec_1 == rec_2
    assert rec_1.status is AutomationStatus.PENDING
    assert rec_1.created_at.utcoffset() == timedelta(0)
    assert len(list_automation_logs(session)) == 1


def test_update_automation_status_and_missing_key(session: Session) -> None:
    _seed_customer(session, "cus-1")
    event = AutomationEvent(
        customer_id="cus-1",
        action_type=HEALTH_CRITICAL_ACTION,
        dedupe_key="health_critical:cus-1:2026-04-15",
        payload={"score": 45},
        created_at=AS_OF,
    )
    record_automation_event(session, event)

    updated = update_automation_status(
        session, event.dedupe_key, AutomationStatus.SENT
    )
    missing = update_automation_status(
        session, "does-not-exist", AutomationStatus.FAILED
    )
    session.commit()

    assert updated is not None
    assert updated.status is AutomationStatus.SENT
    assert missing is None


def test_list_automation_logs_filters(session: Session) -> None:
    _seed_customer(session, "cus-1")
    _seed_customer(session, "cus-2")

    e1 = AutomationEvent(
        customer_id="cus-1",
        action_type=HEALTH_CRITICAL_ACTION,
        dedupe_key="health_critical:cus-1:2026-04-15",
        payload={"score": 40},
        created_at=AS_OF,
    )
    e2 = AutomationEvent(
        customer_id="cus-1",
        action_type=P1_SLA_BREACH_ACTION,
        dedupe_key="p1_sla_breach:cus-1:tkt-1",
        payload={"ticket_id": "tkt-1"},
        created_at=AS_OF + timedelta(minutes=5),
    )
    e3 = AutomationEvent(
        customer_id="cus-2",
        action_type=HEALTH_CRITICAL_ACTION,
        dedupe_key="health_critical:cus-2:2026-04-15",
        payload={"score": 25},
        created_at=AS_OF + timedelta(minutes=10),
    )

    record_automation_event(session, e1, status=AutomationStatus.SENT)
    record_automation_event(session, e2, status=AutomationStatus.FAILED)
    record_automation_event(session, e3, status=AutomationStatus.SENT)
    session.commit()

    assert [r.dedupe_key for r in list_automation_logs(session)] == [
        e1.dedupe_key,
        e2.dedupe_key,
        e3.dedupe_key,
    ]
    assert [r.dedupe_key for r in list_automation_logs(session, customer_id="cus-1")] == [
        e1.dedupe_key,
        e2.dedupe_key,
    ]
    assert [
        r.dedupe_key for r in list_automation_logs(session, status=AutomationStatus.SENT)
    ] == [e1.dedupe_key, e3.dedupe_key]
    assert [
        r.dedupe_key
        for r in list_automation_logs(
            session, customer_id="cus-1", status=AutomationStatus.FAILED
        )
    ] == [e2.dedupe_key]
