from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum

from app.domain.exceptions import InvalidEntityError
from app.domain.models import _ensure_utc


class ChurnRisk(Enum):
    LOW = "low"
    MEDIUM = "medium"
    CRITICAL = "critical"


@dataclass(frozen=True)
class HealthReport:
    """Deterministic customer health snapshot evaluated as of a UTC timestamp."""

    customer_id: str
    as_of: datetime
    score: int
    churn_risk: ChurnRisk
    active_mrr: Decimal
    usage_change_pct: float | None
    open_p1_count: int
    sla_breached_ticket_ids: tuple[str, ...]
    reasons: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.customer_id, str) or not self.customer_id.strip():
            raise InvalidEntityError("customer_id must be a non-empty string")
        _ensure_utc(self.as_of, "as_of")
        if isinstance(self.score, bool) or not isinstance(self.score, int):
            raise InvalidEntityError("score must be an int")
        if not (0 <= self.score <= 100):
            raise InvalidEntityError("score must be between 0 and 100")
        if not isinstance(self.churn_risk, ChurnRisk):
            raise InvalidEntityError("churn_risk must be a ChurnRisk")
