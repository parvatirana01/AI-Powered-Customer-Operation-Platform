from collections.abc import Generator

from sqlalchemy.orm import Session, sessionmaker

from app.automation.notifiers import AlertNotifier, build_notifier_from_env
from app.db.session import SessionLocal


def get_db() -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session per request and always close it in finally."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_session_factory() -> sessionmaker[Session]:
    """Return the sessionmaker used by background tasks to open fresh sessions."""
    return SessionLocal


def get_notifier() -> AlertNotifier:
    """Return the configured alert notifier (WebhookNotifier or LoggingNotifier)."""
    return build_notifier_from_env()
