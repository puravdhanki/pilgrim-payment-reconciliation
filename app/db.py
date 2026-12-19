"""Database engine and sessions."""
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.config import required


def make_engine(url: str) -> Engine:
    # Hosts hand out postgres:// URLs; SQLAlchemy needs the driver named.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+psycopg://" + url[len(prefix):]
    if url == "sqlite://":  # in-memory, used by tests: one shared connection
        return create_engine(url, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    # pre_ping replaces connections the database closed while it was asleep
    return create_engine(url, pool_pre_ping=True)


@lru_cache
def get_engine() -> Engine:
    return make_engine(required("DATABASE_URL"))


def get_session():
    with Session(get_engine()) as session:
        yield session
