from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from ..models import Scope, Source
from .collect import canonical_url

ALLOWED_PROVIDERS = {"rss", "json_api", "web_diff", "manual"}
ALLOWED_RIGHTS = {"link_only", "excerpt", "licensed_full"}
ALLOWED_QUALITY_TIERS = {"primary", "curated", "specialist", "aggregator", "broad_feed", "jobs", "press_release"}


def _package_sources_path(filename: str) -> Path:
    """Locate a packaged data file in both repo layout and flattened images.

    Repo checkout: ``apps/api/app/services/source_catalog.py`` -> repo root at parents[4].
    Container:     ``/app/app/services/source_catalog.py`` -> ``/app`` at parents[2].
    Walking all ancestors avoids assuming a fixed depth.
    """
    relative = Path("packages") / "sources" / filename
    for base in Path(__file__).resolve().parents:
        candidate = base / relative
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"packaged source data not found: packages/sources/{filename}")


def catalog_path() -> Path:
    return _package_sources_path("catalog.json")


def industry_templates_path() -> Path:
    return _package_sources_path("industry-templates.json")


def load_industry_templates() -> Dict[str, Any]:
    with industry_templates_path().open(encoding="utf-8") as handle:
        return json.load(handle)


def load_catalog() -> Dict[str, Any]:
    path = catalog_path()
    with path.open(encoding="utf-8") as handle:
        data = json.load(handle)
    sources = data.get("sources")
    if not isinstance(sources, list):
        raise ValueError("source catalog must contain a sources array")
    seen = set()
    for item in sources:
        if not isinstance(item, dict) or not item.get("id") or not item.get("url"):
            raise ValueError("source catalog entry requires id and url")
        if item["id"] in seen:
            raise ValueError(f"duplicate source catalog id: {item['id']}")
        seen.add(item["id"])
        if item.get("provider") not in ALLOWED_PROVIDERS:
            raise ValueError(f"unsupported provider for {item['id']}")
        if item.get("rights") not in ALLOWED_RIGHTS:
            raise ValueError(f"unsupported rights for {item['id']}")
        if item.get("qualityTier") not in ALLOWED_QUALITY_TIERS:
            raise ValueError(f"unsupported quality tier for {item['id']}")
        channels = data.get("channels") or {}
        if channels and item.get("channel") not in channels:
            raise ValueError(f"unsupported channel for {item['id']}")
    return data


def import_catalog(
    db: DBSession,
    *,
    scope_id: str,
    include_web: bool = False,
    channels: Optional[List[str]] = None,
    source_ids: Optional[List[str]] = None,
    dry_run: bool = False,
    schedule_override: Optional[int] = None,
    rights_override: Optional[str] = None,
    commit: bool = True,
) -> Dict[str, Any]:
    """Idempotently import all catalog sources into a scope (no network, no fetching).

    Every catalog source is enabled by default. ``include_web`` is kept for API
    compatibility only; web_diff sources are no longer gated behind it.
    """
    catalog = load_catalog()
    scope = db.get(Scope, scope_id)
    if scope is None:
        raise ValueError(f"scope not found: {scope_id}")
    if rights_override is not None and rights_override not in ALLOWED_RIGHTS:
        raise ValueError("rights_override must be link_only, excerpt or licensed_full")
    wanted = set(source_ids or [])
    imported = skipped = updated = reactivated = 0
    imported_ids: List[str] = []
    hosts = set()
    for item in catalog["sources"]:
        if wanted and item["id"] not in wanted:
            continue
        if channels and item.get("channel") not in channels:
            continue
        url = item["url"]
        normalized = canonical_url(url)
        host = url.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0].lower()
        hosts.add(host)
        for extra_host in item.get("extraAllowlistHosts") or []:
            hosts.add(str(extra_host).lower())
        existing = db.scalar(
            select(Source).where(
                Source.scope_id == scope_id,
                Source.provider == item["provider"],
                Source.normalized_key == normalized,
            )
        )
        if existing is not None:
            skipped += 1
            old_config = dict(existing.config or {}) if isinstance(existing.config, dict) else {}
            new_config = {
                **old_config,
                "catalogId": item["id"], "catalogVersion": catalog.get("version"),
                "verifiedAt": catalog.get("checkedAt"), "homepage": item.get("homepage"),
                "category": item.get("category"),
                "channel": item.get("channel"), "subcategory": item.get("subcategory"),
                "qualityTier": item.get("qualityTier"), "priority": item.get("priority"),
                "language": item.get("language"),
                **({"contentFilter": item["contentFilter"]} if isinstance(item.get("contentFilter"), dict) else {}),
            }
            # Older catalog upgrades auto-paused low-signal sources. All catalog
            # sources are now enabled by default, so resume only those auto-pauses;
            # manual pauses remain untouched.
            if existing.state == "paused" and old_config.get("pausedByQualityPolicy"):
                existing.state = "active"
                existing.last_error = None
                new_config.pop("pausedByQualityPolicy", None)
                reactivated += 1
            if new_config != old_config:
                existing.config = new_config
                updated += 1
            continue
        imported += 1
        imported_ids.append(item["id"])
        if dry_run:
            continue
        db.add(
            Source(
                name=item["name"],
                provider=item["provider"],
                url=url,
                normalized_key=normalized,
                scope_id=scope_id,
                rights=rights_override or item["rights"],
                schedule_seconds=int(schedule_override or item.get("scheduleSeconds") or 3600),
                state="active",
                config={
                    "catalogId": item["id"], "catalogVersion": catalog.get("version"),
                    "verifiedAt": catalog.get("checkedAt"), "homepage": item.get("homepage"),
                    "category": item.get("category"),
                    "channel": item.get("channel"), "subcategory": item.get("subcategory"),
                    "qualityTier": item.get("qualityTier"), "priority": item.get("priority"),
                    "language": item.get("language"),
                    **({"contentFilter": item["contentFilter"]} if isinstance(item.get("contentFilter"), dict) else {}),
                    **({"maxBytes": item["maxBytes"]} if item.get("maxBytes") else {}),
                    **({"headerProfile": item["headerProfile"]} if item.get("headerProfile") else {}),
                },
                cursor={},
                classification="restricted" if scope.kind == "project" else "internal",
            )
        )
    if dry_run or not commit:
        db.flush()
    else:
        db.commit()
    if dry_run:
        db.rollback()
    return {
        "scopeId": scope_id,
        "catalogVersion": catalog.get("version"),
        "checkedAt": catalog.get("checkedAt"),
        "imported": imported,
        "skipped": skipped,
        "updated": updated,
        "reactivated": reactivated,
        "pausedByQuality": 0,
        "dryRun": dry_run,
        "includeWeb": include_web,
        "importedIds": imported_ids,
        "allowlistHosts": sorted(hosts),
    }


def ensure_default_catalog(db: Optional[DBSession] = None, *, scope_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Import the catalog into the default company scope when one exists."""
    from ..db import SessionLocal

    own_session = db is None
    session = db or SessionLocal()
    try:
        scope = session.get(Scope, scope_id) if scope_id else None
        if scope is None:
            scope = session.get(Scope, "company")
        if scope is None:
            scope = session.scalar(select(Scope).where(Scope.kind == "company").order_by(Scope.created_at.asc()))
        if scope is None:
            return None
        return import_catalog(session, scope_id=scope.id)
    finally:
        if own_session:
            session.close()
