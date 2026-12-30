from __future__ import annotations

import json

from sqlalchemy import select

from app.models import Source
from app.services import collect, source_catalog


def test_json_api_shapes_hf_and_hn():
    hf = json.dumps([{
        "paper": {"id": "2612.00001", "title": "Test Paper", "summary": "Abstract text", "publishedAt": "2026-12-30T00:00:00Z"},
        "title": "Test Paper", "publishedAt": "2026-12-30T08:00:00Z",
    }])
    rows = collect.parse_json_api(hf)
    assert rows[0]["externalId"] == "2612.00001"
    assert rows[0]["url"] == "https://huggingface.co/papers/2612.00001"
    assert rows[0]["content"] == "Abstract text"
    hn = json.dumps({"hits": [{"objectID": "123", "title": "Story", "url": "https://example.com/a", "created_at_i": 1798630538}]})
    rows = collect.parse_json_api(hn)
    assert rows[0]["externalId"] == "123" and rows[0]["url"] == "https://example.com/a"
    assert rows[0]["publishedAt"] is not None


def test_source_catalog_validation_and_idempotent_import(session):
    data = source_catalog.load_catalog()
    assert data["version"] == 1 and len(data["sources"]) == 24
    assert len({item["id"] for item in data["sources"]}) == 24
    assert all(item["provider"] in {"rss", "json_api", "web_diff", "manual"} for item in data["sources"])

    baseline = len(session.scalars(select(Source).where(Source.scope_id == "company")).all())
    dry = source_catalog.import_catalog(session, scope_id="company", dry_run=True)
    assert dry["imported"] == 17 and dry["skipped"] == 0 and dry["dryRun"] is True
    assert len(session.scalars(select(Source).where(Source.scope_id == "company")).all()) == baseline

    first = source_catalog.import_catalog(session, scope_id="company")
    assert first["imported"] == 17 and first["skipped"] == 0
    second = source_catalog.import_catalog(session, scope_id="company")
    assert second["imported"] == 0 and second["skipped"] == 17
    web = source_catalog.import_catalog(session, scope_id="company", include_web=True)
    assert web["imported"] == 7 and web["skipped"] == 17
    rows = session.scalars(select(Source).where(Source.scope_id == "company")).all()
    assert len(rows) == baseline + 24
    catalog_rows = [row for row in rows if row.config.get("catalogId")]
    assert len(catalog_rows) == 24
    try:
        source_catalog.import_catalog(session, scope_id="missing-scope")
        assert False, "expected ValueError for missing scope"
    except ValueError:
        pass
