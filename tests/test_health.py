from app.health import get_health_status


def test_get_health_status_default() -> None:
    result = get_health_status()
    assert result == {"status": "ok", "service": "customer-ops-platform"}


def test_get_health_status_custom_service() -> None:
    result = get_health_status("billing-api")
    assert result == {"status": "ok", "service": "billing-api"}
