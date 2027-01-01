from collections.abc import Generator

from sqlalchemy.orm import Session

from app.db.session import SessionLocal


def get_db() -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session per request and always close it in finally."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
