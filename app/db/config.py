import os

DEFAULT_DATABASE_URL = "sqlite:///./data/customer_ops.db"


def get_database_url() -> str:
    """Return DATABASE_URL from the environment, defaulting to local SQLite."""
    return os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)
