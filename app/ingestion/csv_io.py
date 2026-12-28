import csv
from datetime import datetime, timezone
from pathlib import Path

from app.domain.exceptions import DomainError, IngestionValidationError
from app.domain.models import Customer, CustomerTier
from app.ingestion.models import IngestionResult, RowError

REQUIRED_CUSTOMER_HEADERS = ("customer_id", "name", "tier", "created_at")


def import_customers_csv(path: Path) -> IngestionResult[Customer]:
    """Import Customer records from a UTF-8 CSV file (supports optional BOM).

    Tier values are parsed case-insensitively. Duplicate customer_ids are skipped
    after a valid record with that ID has already been imported.
    """
    result: IngestionResult[Customer] = IngestionResult()
    seen_ids: set[str] = set()

    with path.open(mode="r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            raise IngestionValidationError("CSV file is empty or missing headers")

        normalized_headers = [name.strip() for name in reader.fieldnames]
        reader.fieldnames = normalized_headers
        missing = [h for h in REQUIRED_CUSTOMER_HEADERS if h not in normalized_headers]
        if missing:
            raise IngestionValidationError(
                f"Missing required headers: {', '.join(missing)}"
            )

        for row_number, raw in enumerate(reader, start=2):
            customer_id = (raw.get("customer_id") or "").strip()
            if customer_id and customer_id in seen_ids:
                result.skipped_duplicates += 1
                continue

            name = (raw.get("name") or "").strip()
            tier_raw = (raw.get("tier") or "").strip()
            created_at_raw = (raw.get("created_at") or "").strip()

            try:
                tier = CustomerTier(tier_raw.lower())
                created_at = datetime.fromisoformat(created_at_raw)
                customer = Customer(
                    customer_id=customer_id,
                    name=name,
                    tier=tier,
                    created_at=created_at,
                )
            except (ValueError, DomainError) as exc:
                result.errors.append(
                    RowError(row_number=row_number, reason=str(exc), raw=dict(raw))
                )
                continue

            seen_ids.add(customer.customer_id)
            result.records.append(customer)

    return result


def export_customers_csv(customers: list[Customer], path: Path) -> None:
    """Export Customer records to a clean UTF-8 CSV with ISO-8601 UTC timestamps."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode="w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=REQUIRED_CUSTOMER_HEADERS)
        writer.writeheader()
        for customer in customers:
            writer.writerow(
                {
                    "customer_id": customer.customer_id,
                    "name": customer.name,
                    "tier": customer.tier.value,
                    "created_at": customer.created_at.astimezone(
                        timezone.utc
                    ).isoformat(),
                }
            )
