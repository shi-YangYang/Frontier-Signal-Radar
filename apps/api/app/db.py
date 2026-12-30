from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from typing import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import get_settings


class Base(DeclarativeBase):
    pass


def _connect_args(url: str) -> dict:
    if url.startswith("sqlite"):
        # Concurrent idempotency requests serialize on SQLite's write lock; wait for it
        # instead of failing immediately with "database is locked".
        return {"check_same_thread": False, "timeout": 30}
    return {}


settings = get_settings()
if settings.database_url.startswith("sqlite"):
    # Ensure the parent directory for a file-backed sqlite database exists.
    raw = settings.database_url.replace("sqlite:///", "", 1).split("?", 1)[0]
    if raw and raw != ":memory:":
        parent = os.path.dirname(os.path.abspath(raw))
        os.makedirs(parent, exist_ok=True)

engine = create_engine(
    settings.database_url,
    connect_args=_connect_args(settings.database_url),
    pool_pre_ping=True,
    future=True,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def create_all() -> None:
    # Import models so metadata is populated before create_all.
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)


def reset_engine(url: str) -> None:
    """Test helper: swap the process-wide engine/session for a fresh database."""
    global engine, SessionLocal
    engine.dispose()
    engine = create_engine(url, connect_args=_connect_args(url), pool_pre_ping=True, future=True)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
