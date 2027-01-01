from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

from app.domain.exceptions import InvalidEntityError
from app.domain.models import _ensure_non_empty, _ensure_utc


class AutomationStatus(Enum):
    PENDING = "pending"
    SENT = "sent"
    SKIPPED = "skipped"
    FAILED = "failed"


@dataclass(frozen=True)
class AutomationEvent:
    """Pure, immutable alert event emitted by automation rule evaluation."""

    customer_id: str
    action_type: str
    dedupe_key: str
    payload: dict[str, Any]
    created_at: datetime

    def __post_init__(self) -> None:
        _ensure_non_empty(self.customer_id, "customer_id")
        _ensure_non_empty(self.action_type, "action_type")
        _ensure_non_empty(self.dedupe_key, "dedupe_key")
        if not isinstance(self.payload, dict):
            raise InvalidEntityError("payload must be a dict")
        _ensure_utc(self.created_at, "created_at")


@dataclass(frozen=True)
class AutomationRecord:
    """Domain view of a persisted automation_logs row."""

    id: int
    customer_id: str
    dedupe_key: str
    action_type: str
    status: AutomationStatus
    payload: dict[str, Any]
    created_at: datetime
