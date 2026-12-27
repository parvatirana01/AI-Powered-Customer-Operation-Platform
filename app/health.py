def get_health_status(service: str = "customer-ops-platform") -> dict[str, str]:
    """Return an ok status payload for the given service."""
    return {"status": "ok", "service": service}
