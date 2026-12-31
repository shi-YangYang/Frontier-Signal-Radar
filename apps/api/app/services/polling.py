"""Synchronous polling helpers shared by the API and the local development poller."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from ..db import SessionLocal, utcnow
from ..models import Source


def _aware(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def is_source_due(source: Source, moment: datetime) -> bool:
    last = _aware(source.last_run_at)
    if last is None:
        return True
    failures = int(source.consecutive_failures or 0)
    interval = max(60, int(source.schedule_seconds or 3600))
    if failures:
        interval = min(interval * (2 ** min(failures, 4)), 86_400)
    return last + timedelta(seconds=interval) <= _aware(moment)


def select_sources_for_poll(
    db: DBSession,
    *,
    scope_id: Optional[str] = None,
    limit: int = 3,
    respect_interval: bool = True,
    now: Optional[datetime] = None,
) -> List[Source]:
    moment = _aware(now) or utcnow()
    limit = max(1, min(int(limit or 1), 50))
    stmt = select(Source).where(Source.state.in_(("active", "error")), Source.provider != "manual")
    if scope_id:
        stmt = stmt.where(Source.scope_id == scope_id)
    sources = db.scalars(stmt.order_by(Source.last_run_at.asc().nullsfirst(), Source.created_at.asc())).all()
    picked: List[Source] = []
    for source in sources:
        if respect_interval and not is_source_due(source, moment):
            continue
        picked.append(source)
        if len(picked) >= limit:
            break
    return picked


def poll_sources_sync(
    *,
    scope_id: Optional[str] = None,
    limit: int = 2,
    respect_interval: bool = True,
    force: bool = False,
) -> Dict[str, Any]:
    """Poll a small batch in-process (no broker). Returns one summary per source."""
    limit = max(1, min(int(limit or 1), 50))
    db = SessionLocal()
    try:
        picked = select_sources_for_poll(
            db,
            scope_id=scope_id,
            limit=limit,
            respect_interval=respect_interval,
        )
        queue = [{"id": s.id, "name": s.name} for s in picked]
    finally:
        db.close()

    from workers.jobs import poll_source

    results: List[Dict[str, Any]] = []
    for source in queue:
        try:
            result = poll_source(source["id"], force=force)
        except Exception as exc:  # keep the batch running and expose the failure
            result = {"status": "failed", "sourceId": source["id"], "error": f"{type(exc).__name__}: {str(exc)[:240]}"}
        counts = result.get("counts") if isinstance(result.get("counts"), dict) else {}
        results.append(
            {
                "sourceId": source["id"],
                "sourceName": source["name"],
                "status": result.get("status") or "unknown",
                "fetched": result.get("fetched", counts.get("fetched", 0)),
                "createdPosts": counts.get("createdPosts", 0),
                "rejectedByQuality": counts.get("rejectedByQuality", 0),
                "error": (str(result.get("error") or result.get("reason") or "")[:300] or None),
            }
        )
    return {"count": len(results), "results": results}
