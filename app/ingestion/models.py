from dataclasses import dataclass, field
from typing import Any, Generic, TypeVar

T = TypeVar("T")


@dataclass
class RowError:
    row_number: int
    reason: str
    raw: dict[str, Any]


@dataclass
class IngestionResult(Generic[T]):
    records: list[T] = field(default_factory=list)
    errors: list[RowError] = field(default_factory=list)
    skipped_duplicates: int = 0
