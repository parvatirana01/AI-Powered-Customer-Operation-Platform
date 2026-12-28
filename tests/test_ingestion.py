from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.domain.exceptions import IngestionValidationError
from app.domain.models import Customer, CustomerTier
from app.ingestion.csv_io import export_customers_csv, import_customers_csv


def _write_csv(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_text(text, encoding=encoding)
    return path


def test_import_all_valid_customers(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "customers.csv",
        (
            "customer_id,name,tier,created_at\n"
            " cus-1 , Acme Corp ,STARTER,2026-01-01T10:00:00Z\n"
            "cus-2,Beta Inc,Growth,2026-01-02T12:30:00+00:00\n"
            "cus-3,Gamma LLC,enterprise,2026-01-03T08:15:00Z\n"
        ),
    )

    result = import_customers_csv(csv_path)

    assert result.errors == []
    assert result.skipped_duplicates == 0
    assert result.records == [
        Customer(
            customer_id="cus-1",
            name="Acme Corp",
            tier=CustomerTier.STARTER,
            created_at=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
        ),
        Customer(
            customer_id="cus-2",
            name="Beta Inc",
            tier=CustomerTier.GROWTH,
            created_at=datetime(2026, 1, 2, 12, 30, tzinfo=timezone.utc),
        ),
        Customer(
            customer_id="cus-3",
            name="Gamma LLC",
            tier=CustomerTier.ENTERPRISE,
            created_at=datetime(2026, 1, 3, 8, 15, tzinfo=timezone.utc),
        ),
    ]


def test_import_mixed_valid_and_invalid_rows(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "mixed.csv",
        (
            "customer_id,name,tier,created_at\n"
            "cus-1,Acme,starter,2026-01-01T00:00:00Z\n"
            "cus-2,Bad Tier,vip,2026-01-02T00:00:00Z\n"
            "cus-3,   ,growth,2026-01-03T00:00:00Z\n"
            "cus-4,Naive Date,starter,2026-01-04T00:00:00\n"
            "cus-5,IST Date,enterprise,2026-01-05T00:00:00+05:30\n"
            "cus-6,Omega,growth,2026-01-06T00:00:00Z\n"
        ),
    )

    result = import_customers_csv(csv_path)

    assert [c.customer_id for c in result.records] == ["cus-1", "cus-6"]
    assert result.skipped_duplicates == 0
    assert [err.row_number for err in result.errors] == [3, 4, 5, 6]
    assert result.errors[0].raw["customer_id"] == "cus-2"
    assert result.errors[1].raw["customer_id"] == "cus-3"
    assert result.errors[2].raw["customer_id"] == "cus-4"
    assert result.errors[3].raw["customer_id"] == "cus-5"
    assert all(err.reason for err in result.errors)


def test_import_skips_duplicate_customer_id(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "dupes.csv",
        (
            "customer_id,name,tier,created_at\n"
            "cus-1,First Name,starter,2026-01-01T00:00:00Z\n"
            " cus-1 ,Duplicate Name,enterprise,2026-01-02T00:00:00Z\n"
            "cus-2,Second Customer,growth,2026-01-03T00:00:00Z\n"
        ),
    )

    result = import_customers_csv(csv_path)

    assert result.errors == []
    assert result.skipped_duplicates == 1
    assert [c.customer_id for c in result.records] == ["cus-1", "cus-2"]
    assert result.records[0].name == "First Name"


def test_invalid_row_does_not_block_later_valid_same_id(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "retry_id.csv",
        (
            "customer_id,name,tier,created_at\n"
            "cus-1,Bad Row,unknown,2026-01-01T00:00:00Z\n"
            "cus-1,Good Row,starter,2026-01-02T00:00:00Z\n"
        ),
    )

    result = import_customers_csv(csv_path)

    assert result.skipped_duplicates == 0
    assert [err.row_number for err in result.errors] == [2]
    assert [c.name for c in result.records] == ["Good Row"]


@pytest.mark.parametrize(
    "content",
    [
        "",
        "customer_id,name,tier\ncus-1,Acme,starter\n",
        "id,name,tier,created_at\ncus-1,Acme,starter,2026-01-01T00:00:00Z\n",
    ],
)
def test_import_missing_required_headers_raises(tmp_path: Path, content: str) -> None:
    csv_path = _write_csv(tmp_path / "bad_headers.csv", content)

    with pytest.raises(IngestionValidationError):
        import_customers_csv(csv_path)


def test_import_utf8_bom_header(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "bom.csv",
        (
            "\ufeffcustomer_id,name,tier,created_at\n"
            "cus-1,BOM Corp,growth,2026-01-01T00:00:00Z\n"
        ),
        encoding="utf-8",
    )

    result = import_customers_csv(csv_path)

    assert result.errors == []
    assert result.skipped_duplicates == 0
    assert len(result.records) == 1
    assert result.records[0].customer_id == "cus-1"
    assert result.records[0].tier is CustomerTier.GROWTH


def test_export_and_reimport_round_trip(tmp_path: Path) -> None:
    customers = [
        Customer(
            customer_id="cus-1",
            name="Acme, Inc.",
            tier=CustomerTier.STARTER,
            created_at=datetime(2026, 1, 1, 9, 30, 15, tzinfo=timezone.utc),
        ),
        Customer(
            customer_id="cus-2",
            name='Beta "Cloud"',
            tier=CustomerTier.ENTERPRISE,
            created_at=datetime(2026, 2, 14, 18, 45, 0, tzinfo=timezone.utc),
        ),
    ]
    out_path = tmp_path / "exports" / "customers.csv"

    export_customers_csv(customers, out_path)
    reimported = import_customers_csv(out_path)

    assert reimported.errors == []
    assert reimported.skipped_duplicates == 0
    assert reimported.records == customers
