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

    github = json.dumps({"items": [{
        "id": 1, "full_name": "org/repo", "html_url": "https://github.com/org/repo",
        "description": "Agent framework", "language": "Python", "stargazers_count": 1234,
        "pushed_at": "2026-12-30T01:02:03Z",
    }]})
    rows = collect.parse_json_api(github)
    assert rows[0]["externalId"] == "1" and rows[0]["title"] == "org/repo"
    assert rows[0]["url"] == "https://github.com/org/repo" and "stars=1234" in rows[0]["content"]
    jobs = json.dumps({"jobs": [{
        "id": "j1", "title": "AI Engineer", "absolute_url": "https://boards.example/j1",
        "updated_at": "2026-12-30T01:02:03Z", "content": "<p>Build <b>agents</b></p>",
    }]})
    rows = collect.parse_json_api(jobs)
    assert rows[0]["title"] == "AI Engineer" and rows[0]["url"] == "https://boards.example/j1"
    assert "<" not in rows[0]["content"] and "Build" in rows[0]["content"]
    arbeitnow = json.dumps({"data": [{"title": "ML Ops", "url": "https://example.com/job/1",
                                      "description": "Work on models", "created_at": 1798630538}]})
    rows = collect.parse_json_api(arbeitnow)
    assert rows[0]["publishedAt"] is not None


def test_parser_supports_rss1_and_atom_and_browser_headers():
    rdf = """<?xml version="1.0"?><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/">
      <item rdf:about="https://example.com/a"><title>RDF Item</title><link>https://example.com/a</link>
      <description>RDF summary</description><dc:date xmlns:dc="http://purl.org/dc/elements/1.1/">2026-12-30T00:00:00Z</dc:date></item></rdf:RDF>"""
    rows = collect.parse_rss(rdf)
    assert rows[0]["title"] == "RDF Item" and rows[0]["url"] == "https://example.com/a"
    atom = """<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
      <entry><title>v1.0.0</title><id>tag:example</id><link rel="alternate" href="https://example.com/release"/>
      <updated>2026-12-30T00:00:00Z</updated><summary>Release notes</summary></entry></feed>"""
    rows = collect.parse_rss(atom, "https://example.com")
    assert rows[0]["title"] == "v1.0.0" and rows[0]["url"] == "https://example.com/release"
    headers = collect.build_request_headers(
        "https://example.com/feed", headers={"User-Agent": "CustomUA/1.0", "Authorization": "Bearer leak", "Accept-Language": "en-US"},
        profile="chrome-mac",
    )
    assert headers["User-Agent"] == "CustomUA/1.0" and headers["Accept-Language"] == "en-US"
    assert "Authorization" not in headers and headers["sec-ch-ua-platform"] == '"macOS"'
    assert collect.build_request_headers("https://example.com", profile="rotate")["User-Agent"].startswith("Mozilla/5.0")


def test_html_titles_are_cleaned_or_rejected_and_web_diff_documents_are_skipped():
    assert collect.clean_title_text("The most compelling <cite>Science</cite> News stories") == "The most compelling Science News stories"
    normalized = collect.normalize_item({
        "title": "<!DOCTYPE html><html lang='en'><head><title>Page</title></head><body>menu</body></html>",
        "url": "https://example.com/a",
    })
    assert normalized["title"] == "无标题"
    assert collect.parse_web_diff("", "<!DOCTYPE html><html><body>navigation</body></html>", "https://example.com/a") == []
    assert collect.parse_web_diff("", "ordinary text line without markup", "https://example.com/a")[0]["title"] == "ordinary text line without markup"


def test_source_catalog_validation_and_idempotent_import(backend, session):
    data = source_catalog.load_catalog()
    total = len(data["sources"])
    default_count = sum(1 for item in data["sources"] if item.get("defaultEnabled"))
    optional_count = total - default_count
    assert data["version"] == 5 and total == 135 and default_count == 63 and optional_count == 72
    tiers = {"primary", "curated", "specialist", "aggregator", "broad_feed", "jobs", "press_release"}
    assert all(item.get("qualityTier") in tiers for item in data["sources"])
    for low_signal in ("aggregator", "broad_feed", "jobs", "press_release"):
        assert not any(item.get("defaultEnabled") for item in data["sources"] if item["qualityTier"] == low_signal)
    by_id = {item["id"]: item for item in data["sources"]}
    assert by_id["google-news-ai"]["defaultEnabled"] is False and by_id["google-news-ai"]["qualityTier"] == "aggregator"
    assert by_id["pr-newswire"]["defaultEnabled"] is False and by_id["pr-newswire"]["qualityTier"] == "press_release"
    assert by_id["remoteok"]["defaultEnabled"] is False and by_id["remoteok"]["qualityTier"] == "jobs"
    assert by_id["arxiv-cs-ai"]["defaultEnabled"] is False and by_id["arxiv-cs-ai"]["qualityTier"] == "broad_feed"
    assert by_id["openai-news"]["defaultEnabled"] is True and by_id["openai-news"]["qualityTier"] == "primary"
    assert by_id["hf-daily-papers"]["defaultEnabled"] is True and by_id["hf-daily-papers"]["qualityTier"] == "curated"
    assert by_id["tldr-ai"]["defaultEnabled"] is True and by_id["tldr-ai"]["category"] == "newsletter"
    assert by_id["the-neuron"]["defaultEnabled"] is False and by_id["the-neuron"]["provider"] == "rss"
    assert by_id["esa-space"]["defaultEnabled"] is True and by_id["esa-space"]["subcategory"] == "space"
    assert by_id["nature-medicine"]["defaultEnabled"] is False and by_id["nature-medicine"]["subcategory"] == "medicine"
    assert by_id["sifted"]["defaultEnabled"] is True and by_id["sifted"]["subcategory"] == "venture"
    assert by_id["semianalysis"]["defaultEnabled"] is False and by_id["semianalysis"]["maxBytes"] >= 4000000
    assert {"space", "physics", "materials", "medicine", "earth_climate"} <= set(data["channels"]["hardtech"]["subcategories"])
    assert {"safety", "analysis"} <= set(data["channels"]["ai_dev"]["subcategories"])
    assert "venture" in data["channels"]["product_business"]["subcategories"]
    source_categories = {"lab", "media", "china", "newsletter", "research", "opensource", "community", "policy", "product", "jobs", "press_release"}
    assert all(item.get("category") in source_categories for item in data["sources"])
    assert set(data["qualityPolicy"]["sourceCategories"]) == source_categories
    assert by_id["github-pytorch-releases"]["category"] == "opensource"
    assert by_id["nasa"]["category"] == "lab"
    assert by_id["pr-newswire"]["category"] == "press_release"
    assert by_id["remoteok"]["category"] == "jobs"
    assert by_id["nist-news"]["category"] == "policy"
    assert len({item["id"] for item in data["sources"]}) == total
    assert all(item["provider"] in {"rss", "json_api", "web_diff", "manual"} for item in data["sources"])
    assert {item["channel"] for item in data["sources"]} == {"ai_dev", "hardtech", "product_business", "industry"}
    templates = source_catalog.load_industry_templates()
    assert set(templates["channels"]) == {"ai_dev", "hardtech", "product_business", "industry"}
    assert all(item["channel"] in templates["channels"] for item in data["sources"])
    assert any(t.get("urlTemplate", "").startswith("https://news.google.com/rss/") for t in templates["channels"]["industry"]["queryTemplates"])

    baseline = len(session.scalars(select(Source).where(Source.scope_id == "company")).all())
    dry = source_catalog.import_catalog(session, scope_id="company", dry_run=True)
    assert dry["imported"] == default_count and dry["skipped"] == 0 and dry["dryRun"] is True
    assert len(session.scalars(select(Source).where(Source.scope_id == "company")).all()) == baseline

    hardtech = source_catalog.import_catalog(session, scope_id="company", channels=["hardtech"], dry_run=True)
    hardtech_count = sum(1 for item in data["sources"] if item.get("defaultEnabled") and item["channel"] == "hardtech")
    assert hardtech["imported"] == hardtech_count

    first = source_catalog.import_catalog(session, scope_id="company")
    assert first["imported"] == default_count and first["skipped"] == 0
    second = source_catalog.import_catalog(session, scope_id="company")
    assert second["imported"] == 0 and second["skipped"] == default_count
    web = source_catalog.import_catalog(session, scope_id="company", include_web=True)
    web_diff_count = sum(1 for item in data["sources"] if item["provider"] == "web_diff")
    assert web_diff_count == 9
    assert web["imported"] == web_diff_count and web["skipped"] == default_count
    # includeWeb must NOT pull in broad feeds, aggregators, job boards or press releases.
    explicit_non_web = [
        item["id"] for item in data["sources"]
        if not item.get("defaultEnabled") and item["provider"] != "web_diff"
    ]
    assert len(explicit_non_web) == optional_count - web_diff_count
    explicit = source_catalog.import_catalog(session, scope_id="company", source_ids=explicit_non_web)
    assert explicit["imported"] == len(explicit_non_web) and explicit["skipped"] == 0
    rows = session.scalars(select(Source).where(Source.scope_id == "company")).all()
    assert len(rows) == baseline + total
    catalog_rows = [row for row in rows if row.config.get("catalogId")]
    assert len(catalog_rows) == total
    assert {row.config.get("channel") for row in catalog_rows} == {"ai_dev", "hardtech", "product_business", "industry"}
    try:
        source_catalog.import_catalog(session, scope_id="missing-scope")
        assert False, "expected ValueError for missing scope"
    except ValueError:
        pass


def test_catalog_upgrade_pauses_legacy_low_signal_sources_but_keeps_explicit_opt_in(backend, session):
    data = source_catalog.load_catalog()
    by_id = {item["id"]: item for item in data["sources"]}
    for sid, opt_in in (("google-news-ai", False), ("pr-newswire", True)):
        item = by_id[sid]
        session.add(Source(
            id=f"legacy-{sid}", name=item["name"], provider=item["provider"], url=item["url"],
            normalized_key=source_catalog.canonical_url(item["url"]), scope_id="team-product",
            rights=item["rights"], state="active", config={
                "catalogId": sid, "catalogVersion": 1, "channel": item["channel"],
                "subcategory": item["subcategory"], "qualityTier": item["qualityTier"],
                **({"qualityOptIn": True} if opt_in else {}),
            }, cursor={}, classification="internal",
        ))
    session.commit()
    result = source_catalog.import_catalog(session, scope_id="team-product")
    assert result["pausedByQuality"] == 1
    session.expire_all()
    legacy_news = session.get(Source, "legacy-google-news-ai")
    legacy_pr = session.get(Source, "legacy-pr-newswire")
    assert legacy_news.state == "paused"
    assert legacy_news.config["catalogVersion"] == data["version"]
    assert legacy_news.config["qualityTier"] == "aggregator"
    assert legacy_news.config["pausedByQualityPolicy"] == data["version"]
    assert legacy_pr.state == "active" and legacy_pr.config.get("qualityOptIn") is True
    # None of the other opt-in-only sources were silently imported by a default import.
    team_catalog = [s for s in session.scalars(select(Source).where(Source.scope_id == "team-product")).all() if s.config.get("catalogId")]
    assert {s.config["catalogId"] for s in team_catalog} == {
        "google-news-ai", "pr-newswire",
        *{item["id"] for item in data["sources"] if item["defaultEnabled"]},
    }


def test_source_catalog_api_and_import_permissions(backend, admin, employee):
    catalog = admin.get("/api/v1/sources/catalog")
    assert catalog.status_code == 200, catalog.text
    payload = catalog.json()["data"]
    assert payload["catalogTotal"] == 135 and payload["defaultTotal"] == 63
    assert len(payload["channels"]) == 4
    assert {c["key"] for c in payload["channels"]} == {"ai_dev", "hardtech", "product_business", "industry"}
    assert payload["channels"][0]["count"] >= payload["channels"][0]["defaultCount"]

    hardtech = admin.get("/api/v1/sources/catalog?channel=hardtech")
    assert hardtech.status_code == 200
    hard_payload = hardtech.json()["data"]
    assert hard_payload["total"] == 43
    assert all(item["channel"] == "hardtech" for item in hard_payload["items"])
    hard_default = next(c["defaultCount"] for c in payload["channels"] if c["key"] == "hardtech")
    assert hard_default == 22
    assert all(
        item["qualityTier"] not in ("aggregator", "broad_feed", "jobs", "press_release")
        for item in hard_payload["items"] if item["defaultEnabled"]
    )
    searched = admin.get("/api/v1/sources/catalog?q=Nature")
    assert any(item["id"] == "nature" for item in searched.json()["data"]["items"])
    invalid_channel = admin.get("/api/v1/sources/catalog?channel=unknown")
    assert invalid_channel.status_code == 422
    newsletters = admin.get("/api/v1/sources/catalog?category=newsletter")
    assert newsletters.status_code == 200
    news_data = newsletters.json()["data"]
    assert any(item["id"] == "tldr-ai" for item in news_data["items"])
    assert all(item["category"] == "newsletter" for item in news_data["items"])
    assert "newsletter" in payload["categories"] and payload["qualityPolicy"]["tiers"]
    assert admin.get("/api/v1/sources/catalog?category=unknown-kind").status_code == 422

    denied = employee.post("/api/v1/sources/catalog/import", json={"scopeId": "company", "channel": "hardtech"})
    assert denied.status_code == 403
    missing = admin.post("/api/v1/sources/catalog/import", json={"scopeId": "missing-scope", "channel": "hardtech"})
    assert missing.status_code == 404
    invalid = admin.post("/api/v1/sources/catalog/import", json={"scopeId": "company", "channel": "unknown"})
    assert invalid.status_code == 422

    first = admin.post("/api/v1/sources/catalog/import", json={"scopeId": "company", "channel": "hardtech"})
    assert first.status_code == 201, first.text
    first_data = first.json()["data"]
    assert first_data["imported"] == hard_default and first_data["skipped"] == 0
    assert "spectrum.ieee.org" in first_data["allowlistHosts"]
    again = admin.post("/api/v1/sources/catalog/import", json={"scopeId": "company", "channel": "hardtech"})
    assert again.status_code == 201
    assert again.json()["data"]["imported"] == 0 and again.json()["data"]["skipped"] == hard_default

    # Explicit optional source import works without includeWeb; non-existent scope/id is ignored safely.
    single = admin.post(
        "/api/v1/sources/catalog/import",
        json={"scopeId": "company", "ids": ["openai-pricing", "does-not-exist"]},
    )
    assert single.status_code == 201, single.text
    assert single.json()["data"]["imported"] == 1
    listed = admin.get("/api/v1/sources?scopeId=company&limit=100").json()["data"]["items"]
    assert any(source["url"] == "https://openai.com/api/pricing/" for source in listed)
    allowed = admin.get("/api/v1/sources/catalog?channel=ai_dev")
    assert allowed.status_code == 200


def test_source_catalog_locates_packaged_data_in_flattened_container(tmp_path, monkeypatch):
    fake_module = tmp_path / "app" / "app" / "services" / "source_catalog.py"
    fake_module.parent.mkdir(parents=True)
    fake_module.write_text("", encoding="utf-8")
    packaged = tmp_path / "app" / "packages" / "sources"
    packaged.mkdir(parents=True)
    (packaged / "catalog.json").write_text("{}", encoding="utf-8")
    (packaged / "industry-templates.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(source_catalog, "__file__", str(fake_module))
    assert source_catalog.catalog_path() == packaged / "catalog.json"
    assert source_catalog.industry_templates_path() == packaged / "industry-templates.json"

    (packaged / "catalog.json").unlink()
    try:
        source_catalog.catalog_path()
    except FileNotFoundError as exc:
        assert "packaged source data not found" in str(exc)
    else:
        raise AssertionError("missing catalog.json must fail clearly")
