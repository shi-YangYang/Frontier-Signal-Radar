from __future__ import annotations

from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.models import Impact, User
from app.seed import seed_demo


def test_seed_demo_respects_foreign_key_order(tmp_path):
    """PostgreSQL enforces FKs immediately; seed data must flush referenced rows first."""
    engine = create_engine(f"sqlite:///{tmp_path / 'seed-fk.sqlite3'}")

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(dbapi_connection, _):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    db = session_factory()
    try:
        summary = seed_demo(db)
        assert summary["events"] == 5
        assert db.scalar(select(func.count()).select_from(Impact)) == 1
        impact = db.get(Impact, "imp-demo-1")
        assert impact is not None and impact.profile_revision_id == "prf-rev-1"
        assert db.get(User, "usr_admin") is not None
        # Idempotent re-run against the same database must remain FK-safe.
        seed_demo(db)
        assert db.scalar(select(func.count()).select_from(Impact)) == 1
    finally:
        db.close()
        engine.dispose()
