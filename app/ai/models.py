from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

from app.automation.models import AutomationRecord
from app.domain.models import Customer, Subscription, SupportTicket, UsageMetric
from app.intelligence.models import HealthReport


class GenerationMode(Enum):
    LLM = "llm"
    FALLBACK = "fallback"


@dataclass(frozen=True)
class CustomerContext:
    """Bounded, deterministic snapshot of a customer's operational state."""

    customer: Customer
    health: HealthReport
    total_arr: Decimal
    subscriptions: tuple[Subscription, ...]
    recent_tickets: tuple[SupportTicket, ...]
    recent_metrics: tuple[UsageMetric, ...]
    recent_alerts: tuple[AutomationRecord, ...]
    sources: tuple[str, ...]


@dataclass(frozen=True)
class AskAnswer:
    """Grounded Q&A response for a single customer."""

    customer_id: str
    question: str
    answer: str
    key_metrics: dict[str, str]
    sources: tuple[str, ...]
    mode: GenerationMode
    fallback_reason: str | None = None


@dataclass(frozen=True)
class CustomerBrief:
    """Structured executive brief for a single customer."""

    customer_id: str
    executive_summary: str
    risk_highlights: tuple[str, ...]
    recommended_actions: tuple[str, ...]
    key_metrics: dict[str, str]
    sources: tuple[str, ...]
    mode: GenerationMode
    fallback_reason: str | None = None
