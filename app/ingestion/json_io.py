import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TypeVar

from app.domain.exceptions import DomainError, IngestionValidationError
from app.domain.models import Customer, Subscription
from app.ingestion.models import IngestionResult, RowError
from app.ingestion.parsers import (
    _extract_id,
    _parse_customer,
    _parse_subscription,
    _serialize_customer,
    _serialize_subscription,
)

T = TypeVar("T")


def _import_json(
    path: Path,
    id_field: str,
    parser: Callable[[Mapping[str, Any]], T],
) -> IngestionResult[T]:
    """Import records from a JSON list; row_number is the 1-indexed list position."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise IngestionValidationError(f"Malformed JSON: {exc.msg}") from exc

    if not isinstance(payload, list):
        raise IngestionValidationError("JSON root must be a list of objects")

    result: IngestionResult[T] = IngestionResult()
    seen_ids: set[str] = set()

    for row_number, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            result.errors.append(
                RowError(
                    row_number=row_number,
                    reason="Expected a JSON object for each record",
                    raw={"value": item},
                )
            )
            continue

        record_id = _extract_id(item, id_field)
        if record_id and record_id in seen_ids:
            result.skipped_duplicates += 1
            continue

        try:
            record = parser(item)
        except (ValueError, DomainError) as exc:
            result.errors.append(
                RowError(row_number=row_number, reason=str(exc), raw=dict(item))
            )
            continue

        seen_ids.add(getattr(record, id_field))
        result.records.append(record)

    return result


def import_customers_json(path: Path) -> IngestionResult[Customer]:
    """Import Customer records from a JSON list.

    Fails fast with IngestionValidationError on malformed JSON or non-list root.
    RowError.row_number uses the 1-indexed list position.
    """
    return _import_json(path, "customer_id", _parse_customer)


def export_customers_json(customers: list[Customer], path: Path) -> None:
    """Export Customer records to a UTF-8 JSON file with ISO-8601 UTC timestamps."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [_serialize_customer(customer) for customer in customers]
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def import_subscriptions_json(path: Path) -> IngestionResult[Subscription]:
    """Import Subscription records from a JSON list.

    Fails fast with IngestionValidationError on malformed JSON or non-list root.
    Monetary amounts must be decimal strings (e.g., "99.95") or integers; raw JSON
    floats and booleans are quarantined into RowError.
    RowError.row_number uses the 1-indexed list position.
    """
    return _import_json(path, "subscription_id", _parse_subscription)


def export_subscriptions_json(subscriptions: list[Subscription], path: Path) -> None:
    """Export Subscription records to a UTF-8 JSON file with string amounts."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [_serialize_subscription(sub) for sub in subscriptions]
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
