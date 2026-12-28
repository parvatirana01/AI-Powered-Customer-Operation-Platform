from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path

import pytest

from app.domain.exceptions import IngestionValidationError
from app.domain.models import (
    BillingCycle,
    Customer,
    CustomerTier,
    Subscription,
    SubscriptionStatus,
)
from app.ingestion.csv_io import (
    export_customers_csv,
    export_subscriptions_csv,
    import_customers_csv,
    import_subscriptions_csv,
)
from app.ingestion.json_io import (
    export_customers_json,
    export_subscriptions_json,
    import_customers_json,
    import_subscriptions_json,
)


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


def test_import_valid_subscriptions_csv_and_blank_end_date(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "subs.csv",
        (
            "subscription_id,customer_id,billing_cycle,amount,status,start_date,end_date\n"
            "sub-1,cus-1,MONTHLY,99.95,ACTIVE,2026-01-01,\n"
            "sub-2,cus-2,annual,1200.00,paused,2026-02-01,2026-08-01\n"
        ),
    )

    result = import_subscriptions_csv(csv_path)

    assert result.errors == []
    assert result.skipped_duplicates == 0
    assert result.records == [
        Subscription(
            subscription_id="sub-1",
            customer_id="cus-1",
            billing_cycle=BillingCycle.MONTHLY,
            amount=Decimal("99.95"),
            status=SubscriptionStatus.ACTIVE,
            start_date=date(2026, 1, 1),
            end_date=None,
        ),
        Subscription(
            subscription_id="sub-2",
            customer_id="cus-2",
            billing_cycle=BillingCycle.ANNUAL,
            amount=Decimal("1200.00"),
            status=SubscriptionStatus.PAUSED,
            start_date=date(2026, 2, 1),
            end_date=date(2026, 8, 1),
        ),
    ]


def test_import_subscriptions_csv_without_end_date_column(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "subs_no_end.csv",
        (
            "subscription_id,customer_id,billing_cycle,amount,status,start_date\n"
            "sub-1,cus-1,monthly,49.00,active,2026-01-01\n"
        ),
    )

    result = import_subscriptions_csv(csv_path)

    assert result.errors == []
    assert len(result.records) == 1
    assert result.records[0].end_date is None


def test_import_subscriptions_csv_invalid_rows(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "subs_bad.csv",
        (
            "subscription_id,customer_id,billing_cycle,amount,status,start_date,end_date\n"
            "sub-1,cus-1,monthly,100.00,active,2026-01-01,\n"
            "sub-2,cus-1,monthly,abc,active,2026-01-01,\n"
            "sub-3,cus-1,monthly,$100,active,2026-01-01,\n"
            "sub-4,cus-1,monthly,100.00,active,2026-02-01,2026-01-01\n"
            "sub-5,cus-1,monthly,-10.00,active,2026-01-01,\n"
            "sub-6,cus-1,monthly,0.00,active,2026-01-01,\n"
            "sub-7,cus-1,weekly,100.00,active,2026-01-01,\n"
            "sub-8,cus-1,monthly,100.00,active,not-a-date,\n"
            "sub-9,cus-1,annual,1200.00,trial,2026-03-01,\n"
        ),
    )

    result = import_subscriptions_csv(csv_path)

    assert [s.subscription_id for s in result.records] == ["sub-1", "sub-9"]
    assert result.skipped_duplicates == 0
    assert [err.row_number for err in result.errors] == [3, 4, 5, 6, 7, 8, 9]
    assert all(err.reason for err in result.errors)


def test_import_subscriptions_csv_skips_duplicate_id(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "subs_dupes.csv",
        (
            "subscription_id,customer_id,billing_cycle,amount,status,start_date,end_date\n"
            "sub-1,cus-1,monthly,100.00,active,2026-01-01,\n"
            " sub-1 ,cus-1,annual,999.00,active,2026-02-01,\n"
        ),
    )

    result = import_subscriptions_csv(csv_path)

    assert result.errors == []
    assert result.skipped_duplicates == 1
    assert len(result.records) == 1
    assert result.records[0].amount == Decimal("100.00")


def test_import_subscriptions_csv_missing_header_raises(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "subs_missing_header.csv",
        "subscription_id,customer_id,billing_cycle,amount,status\n",
    )

    with pytest.raises(IngestionValidationError):
        import_subscriptions_csv(csv_path)


def test_export_and_reimport_subscriptions_csv_round_trip(tmp_path: Path) -> None:
    subscriptions = [
        Subscription(
            subscription_id="sub-1",
            customer_id="cus-1",
            billing_cycle=BillingCycle.MONTHLY,
            amount=Decimal("99.95"),
            status=SubscriptionStatus.ACTIVE,
            start_date=date(2026, 1, 1),
            end_date=None,
        ),
        Subscription(
            subscription_id="sub-2",
            customer_id="cus-2",
            billing_cycle=BillingCycle.ANNUAL,
            amount=Decimal("1200.00"),
            status=SubscriptionStatus.CHURNED,
            start_date=date(2025, 1, 1),
            end_date=date(2026, 1, 1),
        ),
    ]
    out_path = tmp_path / "exports" / "subscriptions.csv"

    export_subscriptions_csv(subscriptions, out_path)
    reimported = import_subscriptions_csv(out_path)

    assert reimported.errors == []
    assert reimported.skipped_duplicates == 0
    assert reimported.records == subscriptions


def test_customers_json_round_trip_and_duplicates(tmp_path: Path) -> None:
    customers = [
        Customer(
            customer_id="cus-1",
            name="Acme Corp",
            tier=CustomerTier.ENTERPRISE,
            created_at=datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
        ),
        Customer(
            customer_id="cus-2",
            name="Beta Inc",
            tier=CustomerTier.STARTER,
            created_at=datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc),
        ),
    ]
    out_path = tmp_path / "customers.json"

    export_customers_json(customers, out_path)
    reimported = import_customers_json(out_path)

    assert reimported.errors == []
    assert reimported.skipped_duplicates == 0
    assert reimported.records == customers

    raw_payload = json.loads(out_path.read_text(encoding="utf-8"))
    raw_payload.append(raw_payload[0])
    dupe_path = tmp_path / "customers_dupe.json"
    dupe_path.write_text(json.dumps(raw_payload), encoding="utf-8")

    dupe_result = import_customers_json(dupe_path)
    assert dupe_result.errors == []
    assert dupe_result.skipped_duplicates == 1
    assert dupe_result.records == customers


def test_subscriptions_json_round_trip(tmp_path: Path) -> None:
    subscriptions = [
        Subscription(
            subscription_id="sub-1",
            customer_id="cus-1",
            billing_cycle=BillingCycle.MONTHLY,
            amount=Decimal("99.95"),
            status=SubscriptionStatus.ACTIVE,
            start_date=date(2026, 1, 1),
            end_date=None,
        ),
        Subscription(
            subscription_id="sub-2",
            customer_id="cus-2",
            billing_cycle=BillingCycle.ANNUAL,
            amount=Decimal("1000.00"),
            status=SubscriptionStatus.PAUSED,
            start_date=date(2026, 1, 15),
            end_date=date(2026, 6, 15),
        ),
    ]
    out_path = tmp_path / "subscriptions.json"

    export_subscriptions_json(subscriptions, out_path)
    raw = json.loads(out_path.read_text(encoding="utf-8"))
    assert raw[0]["amount"] == "99.95"
    assert isinstance(raw[0]["amount"], str)

    reimported = import_subscriptions_json(out_path)
    assert reimported.errors == []
    assert reimported.skipped_duplicates == 0
    assert reimported.records == subscriptions


def test_subscriptions_json_amount_float_rejected_string_and_int_accepted(
    tmp_path: Path,
) -> None:
    json_path = tmp_path / "subs_amounts.json"
    payload = [
        {
            "subscription_id": "sub-str",
            "customer_id": "cus-1",
            "billing_cycle": "monthly",
            "amount": "99.95",
            "status": "active",
            "start_date": "2026-01-01",
        },
        {
            "subscription_id": "sub-int",
            "customer_id": "cus-1",
            "billing_cycle": "annual",
            "amount": 1200,
            "status": "active",
            "start_date": "2026-01-01",
        },
        {
            "subscription_id": "sub-float",
            "customer_id": "cus-1",
            "billing_cycle": "monthly",
            "amount": 99.95,
            "status": "active",
            "start_date": "2026-01-01",
        },
        {
            "subscription_id": "sub-bool",
            "customer_id": "cus-1",
            "billing_cycle": "monthly",
            "amount": True,
            "status": "active",
            "start_date": "2026-01-01",
        },
    ]
    json_path.write_text(json.dumps(payload), encoding="utf-8")

    result = import_subscriptions_json(json_path)

    assert [s.subscription_id for s in result.records] == ["sub-str", "sub-int"]
    assert result.records[0].amount == Decimal("99.95")
    assert result.records[1].amount == Decimal("1200")
    assert [err.row_number for err in result.errors] == [3, 4]


@pytest.mark.parametrize("bad_json", ["", "{not valid json", "[1, 2,"])
def test_import_malformed_json_raises(tmp_path: Path, bad_json: str) -> None:
    json_path = tmp_path / "malformed.json"
    json_path.write_text(bad_json, encoding="utf-8")

    with pytest.raises(IngestionValidationError):
        import_customers_json(json_path)
    with pytest.raises(IngestionValidationError):
        import_subscriptions_json(json_path)


@pytest.mark.parametrize("non_list_json", ['{"customer_id": "cus-1"}', '"hello"', "123", "null"])
def test_import_non_list_json_root_raises(tmp_path: Path, non_list_json: str) -> None:
    json_path = tmp_path / "not_list.json"
    json_path.write_text(non_list_json, encoding="utf-8")

    with pytest.raises(IngestionValidationError):
        import_customers_json(json_path)
    with pytest.raises(IngestionValidationError):
        import_subscriptions_json(json_path)


def test_import_json_quarantines_non_dict_items(tmp_path: Path) -> None:
    json_path = tmp_path / "mixed_items.json"
    payload = [
        "not-an-object",
        {
            "customer_id": "cus-1",
            "name": "Valid Corp",
            "tier": "starter",
            "created_at": "2026-01-01T00:00:00Z",
        },
        42,
        None,
    ]
    json_path.write_text(json.dumps(payload), encoding="utf-8")

    result = import_customers_json(json_path)

    assert [c.customer_id for c in result.records] == ["cus-1"]
    assert [err.row_number for err in result.errors] == [1, 3, 4]
    assert result.skipped_duplicates == 0


def test_sample_csv_files_import_cleanly() -> None:
    customers = import_customers_csv(Path("data/sample_customers.csv"))
    subscriptions = import_subscriptions_csv(Path("data/sample_subscriptions.csv"))

    assert customers.errors == []
    assert customers.skipped_duplicates == 0
    assert len(customers.records) == 6

    assert subscriptions.errors == []
    assert subscriptions.skipped_duplicates == 0
    assert len(subscriptions.records) == 6
    customer_ids = {c.customer_id for c in customers.records}
    assert all(s.customer_id in customer_ids for s in subscriptions.records)
