"""Database engine, FastAPI session dependency, and worker-thread session factory."""

from collections.abc import Callable, Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

settings = get_settings()

engine = create_engine(
    settings.DATABASE_URL,
    pool_pre_ping=True,
    hide_parameters=True,
    future=True,
)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    autocommit=False,
    expire_on_commit=False,
    class_=Session,
)

_worker_session_factory: Callable[[], Session] = SessionLocal


def set_worker_session_factory(factory: Callable[[], Session]) -> None:
    """Configure the sessionmaker used by short-lived worker-thread DB operations (e.g., tests)."""
    global _worker_session_factory
    _worker_session_factory = factory


def get_worker_session_factory() -> Callable[[], Session]:
    return _worker_session_factory


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
