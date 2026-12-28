import csv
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

REQUIRED_CUSTOMER_HEADERS = ("customer_id", "name", "tier", "created_at")
REQUIRED_SUBSCRIPTION_HEADERS = (
    "subscription_id",
    "customer_id",
    "billing_cycle",
    "amount",
    "status",
    "start_date",
)
SUBSCRIPTION_EXPORT_HEADERS = (*REQUIRED_SUBSCRIPTION_HEADERS, "end_date")


def _import_csv(
    path: Path,
    required_headers: tuple[str, ...],
    id_field: str,
    parser: Callable[[Mapping[str, Any]], T],
) -> IngestionResult[T]:
    result: IngestionResult[T] = IngestionResult()
    seen_ids: set[str] = set()

    with path.open(mode="r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise IngestionValidationError("CSV file is empty or missing headers")

        normalized_headers = [name.strip() for name in reader.fieldnames]
        reader.fieldnames = normalized_headers
        missing = [h for h in required_headers if h not in normalized_headers]
        if missing:
            raise IngestionValidationError(
                f"Missing required headers: {', '.join(missing)}"
            )

        for row_number, raw in enumerate(reader, start=2):
            record_id = _extract_id(raw, id_field)
            if record_id and record_id in seen_ids:
                result.skipped_duplicates += 1
                continue

            try:
                record = parser(raw)
            except (ValueError, DomainError) as exc:
                result.errors.append(
                    RowError(row_number=row_number, reason=str(exc), raw=dict(raw))
                )
                continue

            seen_ids.add(getattr(record, id_field))
            result.records.append(record)

    return result


def import_customers_csv(path: Path) -> IngestionResult[Customer]:
    """Import Customer records from a UTF-8 CSV file (supports optional BOM).

    Tier values are parsed case-insensitively. Duplicate customer_ids are skipped
    after a valid record with that ID has already been imported.
    """
    return _import_csv(path, REQUIRED_CUSTOMER_HEADERS, "customer_id", _parse_customer)


def export_customers_csv(customers: list[Customer], path: Path) -> None:
    """Export Customer records to a clean UTF-8 CSV with ISO-8601 UTC timestamps."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode="w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REQUIRED_CUSTOMER_HEADERS)
        writer.writeheader()
        for customer in customers:
            writer.writerow(_serialize_customer(customer))


def import_subscriptions_csv(path: Path) -> IngestionResult[Subscription]:
    """Import Subscription records from a UTF-8 CSV file (supports optional BOM).

    end_date is optional; blank strings or an omitted column become None.
    Duplicate subscription_ids are skipped after a valid record is imported.
    """
    return _import_csv(
        path,
        REQUIRED_SUBSCRIPTION_HEADERS,
        "subscription_id",
        _parse_subscription,
    )


def export_subscriptions_csv(subscriptions: list[Subscription], path: Path) -> None:
    """Export Subscription records to a clean UTF-8 CSV file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode="w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SUBSCRIPTION_EXPORT_HEADERS)
        writer.writeheader()
        for subscription in subscriptions:
            writer.writerow(_serialize_subscription(subscription))
