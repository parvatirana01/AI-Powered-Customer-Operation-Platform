from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json

import httpx
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.automation.models import AutomationEvent, AutomationStatus
from app.automation.notifiers import (
    LoggingNotifier,
    WebhookNotifier,
    build_notifier_from_env,
)
from app.automation.rules import HEALTH_CRITICAL_ACTION, P1_SLA_BREACH_ACTION
from app.automation.service import (
    dispatch_automation_events,
    evaluate_and_queue_alerts,
)
from app.db.models import Base
from app.db.repositories import (
    add_usage_metric,
    list_automation_logs,
    record_automation_event,
    save_customer,
    save_subscription,
    save_ticket,
)
from app.db.session import create_db_engine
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

AS_OF = datetime(2026, 4, 15, 12, 0, tzinfo=timezone.utc)


def _event(
    dedupe_key: str = "health_critical:cus-1:2026-04-15",
    customer_id: str = "cus-1",
    action_type: str = HEALTH_CRITICAL_ACTION,
) -> AutomationEvent:
    return AutomationEvent(
        customer_id=customer_id,
        action_type=action_type,
        dedupe_key=dedupe_key,
        payload={"score": 35, "active_mrr": "500.00"},
        created_at=AS_OF,
    )


def _seed_customer(session: Session, customer_id: str = "cus-1") -> None:
    save_customer(
        session,
        Customer(
            customer_id=customer_id,
            name=f"Customer {customer_id}",
            tier=CustomerTier.ENTERPRISE,
            created_at=AS_OF - timedelta(days=90),
        ),
    )


def test_webhook_notifier_posts_expected_json_payload() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"ok": True})

    notifier = WebhookNotifier(
        webhook_url="https://hooks.example.test/alerts",
        timeout_seconds=3.0,
        transport=httpx.MockTransport(handler),
    )
    event = _event()
    notifier.send(event)

    assert captured["method"] == "POST"
    assert captured["url"] == "https://hooks.example.test/alerts"
    assert captured["body"] == {
        "customer_id": "cus-1",
        "action_type": HEALTH_CRITICAL_ACTION,
        "dedupe_key": "health_critical:cus-1:2026-04-15",
        "payload": {"score": 35, "active_mrr": "500.00"},
        "created_at": AS_OF.isoformat(),
    }


@pytest.mark.parametrize("mode", ["http_500", "timeout"])
def test_webhook_notifier_raises_on_non_2xx_and_timeout(mode: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if mode == "http_500":
            return httpx.Response(500, text="server error")
        raise httpx.ReadTimeout("timed out", request=request)

    notifier = WebhookNotifier(
        webhook_url="https://hooks.example.test/alerts",
        timeout_seconds=2.0,
        transport=httpx.MockTransport(handler),
    )
    expected = httpx.HTTPStatusError if mode == "http_500" else httpx.ReadTimeout
    with pytest.raises(expected):
        notifier.send(_event())


@pytest.mark.parametrize(
    "url, timeout",
    [
        ("", 5.0),
        ("   ", 5.0),
        ("https://hooks.example.test/alerts", 0),
        ("https://hooks.example.test/alerts", -1.0),
        ("https://hooks.example.test/alerts", True),
        ("https://hooks.example.test/alerts", float("nan")),
    ],
)
def test_webhook_notifier_validates_config(url: str, timeout: float) -> None:
    with pytest.raises(ValueError):
        WebhookNotifier(webhook_url=url, timeout_seconds=timeout)


def test_build_notifier_from_env_falls_back_when_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ALERT_WEBHOOK_URL", raising=False)
    assert isinstance(build_notifier_from_env(), LoggingNotifier)

    monkeypatch.setenv("ALERT_WEBHOOK_URL", "   ")
    assert isinstance(build_notifier_from_env(), LoggingNotifier)

    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://hooks.example.test/alerts")
    monkeypatch.setenv("ALERT_WEBHOOK_TIMEOUT_SECONDS", "2.5")
    notifier = build_notifier_from_env()
    assert isinstance(notifier, WebhookNotifier)
    assert notifier.webhook_url == "https://hooks.example.test/alerts"
    assert notifier.timeout_seconds == 2.5


def test_dispatch_marks_sent_and_isolates_failures(tmp_path) -> None:
    db_engine = create_db_engine(f"sqlite:///{(tmp_path / 'dispatch.db').as_posix()}")
    Base.metadata.create_all(db_engine)
    session_factory = sessionmaker(
        bind=db_engine, autoflush=False, expire_on_commit=False
    )

    event_fail = _event("health_critical:cus-1:2026-04-15", action_type=HEALTH_CRITICAL_ACTION)
    event_ok = _event("p1_sla_breach:cus-1:tkt-1", action_type=P1_SLA_BREACH_ACTION)

    with session_factory() as session:
        _seed_customer(session, "cus-1")
        record_automation_event(session, event_fail, status=AutomationStatus.PENDING)
        record_automation_event(session, event_ok, status=AutomationStatus.PENDING)
        session.commit()

    class FlakyNotifier:
        def __init__(self) -> None:
            self.sent_keys: list[str] = []

        def send(self, event: AutomationEvent) -> None:
            if event.dedupe_key == event_fail.dedupe_key:
                raise RuntimeError("boom")
            self.sent_keys.append(event.dedupe_key)

    notifier = FlakyNotifier()
    try:
        counts = dispatch_automation_events(
            session_factory, [event_fail, event_ok], notifier
        )
        assert counts == {"sent": 1, "failed": 1}
        assert notifier.sent_keys == [event_ok.dedupe_key]

        with session_factory() as session:
            logs = {r.dedupe_key: r.status for r in list_automation_logs(session)}
            assert logs == {
                event_fail.dedupe_key: AutomationStatus.FAILED,
                event_ok.dedupe_key: AutomationStatus.SENT,
            }

        # Empty events list returns zeros cleanly
        assert dispatch_automation_events(session_factory, [], notifier) == {
            "sent": 0,
            "failed": 0,
        }
    finally:
        db_engine.dispose()


def test_evaluate_and_queue_alerts_is_idempotent(tmp_path) -> None:
    db_engine = create_db_engine(f"sqlite:///{(tmp_path / 'queue.db').as_posix()}")
    Base.metadata.create_all(db_engine)
    try:
        with Session(db_engine) as session:
            _seed_customer(session, "cus-1")
            save_subscription(
                session,
                Subscription(
                    subscription_id="sub-1",
                    customer_id="cus-1",
                    billing_cycle=BillingCycle.MONTHLY,
                    amount=Decimal("500.00"),
                    status=SubscriptionStatus.ACTIVE,
                    start_date=date(2026, 1, 1),
                ),
            )
            save_ticket(
                session,
                SupportTicket(
                    ticket_id="tkt-1",
                    customer_id="cus-1",
                    priority=TicketPriority.P1,
                    status=TicketStatus.OPEN,
                    created_at=AS_OF - timedelta(hours=6),
                ),
            )
            add_usage_metric(
                session,
                UsageMetric("cus-1", "active_seats", 100, AS_OF - timedelta(days=10)),
            )
            add_usage_metric(
                session,
                UsageMetric("cus-1", "active_seats", 40, AS_OF - timedelta(days=2)),
            )
            session.commit()

            first = evaluate_and_queue_alerts(session, AS_OF, metric_name="active_seats")
            session.commit()

            assert len(first.created_records) == 2
            assert first.skipped_count == 0
            assert all(r.status is AutomationStatus.PENDING for r in first.created_records)

            second = evaluate_and_queue_alerts(session, AS_OF, metric_name="active_seats")
            session.commit()

            assert second.created_records == []
            assert second.created_events == []
            assert second.skipped_count == 2
            assert len(list_automation_logs(session)) == 2
    finally:
        db_engine.dispose()
