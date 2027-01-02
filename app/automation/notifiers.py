import logging
import math
import os
from typing import Protocol

import httpx

from app.automation.models import AutomationEvent

logger = logging.getLogger(__name__)

DEFAULT_WEBHOOK_TIMEOUT_SECONDS = 5.0


class AlertNotifier(Protocol):
    def send(self, event: AutomationEvent) -> None: ...


class LoggingNotifier:
    """Default local notifier that logs alerts without making network calls."""

    def send(self, event: AutomationEvent) -> None:
        logger.info(
            "Alert triggered: action=%s customer_id=%s dedupe_key=%s payload=%s",
            event.action_type,
            event.customer_id,
            event.dedupe_key,
            event.payload,
        )


class WebhookNotifier:
    """POSTs alert events as JSON to an external webhook URL."""

    def __init__(
        self,
        webhook_url: str,
        timeout_seconds: float = DEFAULT_WEBHOOK_TIMEOUT_SECONDS,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not isinstance(webhook_url, str) or not webhook_url.strip():
            raise ValueError("webhook_url must be a non-empty string")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError("timeout_seconds must be a positive finite number")

        self.webhook_url = webhook_url.strip()
        self.timeout_seconds = float(timeout_seconds)
        self.transport = transport

    def send(self, event: AutomationEvent) -> None:
        body = {
            "customer_id": event.customer_id,
            "action_type": event.action_type,
            "dedupe_key": event.dedupe_key,
            "payload": event.payload,
            "created_at": event.created_at.isoformat(),
        }
        with httpx.Client(
            timeout=self.timeout_seconds,
            transport=self.transport,
        ) as client:
            response = client.post(self.webhook_url, json=body)
            response.raise_for_status()


def build_notifier_from_env() -> AlertNotifier:
    """Return WebhookNotifier when ALERT_WEBHOOK_URL is set, else LoggingNotifier."""
    url = os.getenv("ALERT_WEBHOOK_URL", "").strip()
    if not url:
        return LoggingNotifier()

    timeout_raw = os.getenv(
        "ALERT_WEBHOOK_TIMEOUT_SECONDS",
        str(DEFAULT_WEBHOOK_TIMEOUT_SECONDS),
    ).strip()
    timeout = (
        float(timeout_raw) if timeout_raw else DEFAULT_WEBHOOK_TIMEOUT_SECONDS
    )
    return WebhookNotifier(webhook_url=url, timeout_seconds=timeout)
