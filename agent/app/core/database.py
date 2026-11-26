"""
Database engine and session factory.

We use SQLAlchemy 2.0 style. The `Base` for ORM models is defined in
`app/models/base.py` — a single declarative_base shared by every model
(this fixes the "multiple Base classes" bug present in the older project).
"""
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from app.core.config import settings


engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,  # avoid stale-connection errors after long idle
    pool_size=10,
    max_overflow=20,
)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
)


def get_db() -> Session:
    """FastAPI dependency. Yields a session, closes it after the request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
