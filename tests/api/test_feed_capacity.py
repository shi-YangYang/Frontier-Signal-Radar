from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.models import Post


def _post(pid: str, *, title: str, content: str, summary: str, level: str, minutes: int):
    observed = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc) + timedelta(minutes=minutes)
    return Post(
        id=pid,
        source_id="src-demo-rss",
        scope_id="company",
        classification="internal",
        external_id=f"ext-{pid}",
        canonical_url=f"https://example.test/feed/{pid}",
        dedupe_key=f"dedupe-{pid}",
        language="zh",
        title=title,
        content=content,
        content_level=level,
        summary=summary,
        fingerprint=f"fp-{pid}",
        published_at=observed,
        observed_at=observed,
        status="active",
        current_rev=1,
        raw={},
    )


def test_feed_query_filters_and_paginates_posts_in_database(analyst, session):
    keyword = "uniqueFeedNeedleXYZ"
    rows = [
        _post("post-feedtest-1", title=f"{keyword} 第一篇", content="正文", summary="摘要", level="excerpt", minutes=1),
        _post("post-feedtest-2", title="第二篇", content="正文", summary=f"{keyword} 摘要", level="excerpt", minutes=2),
        _post("post-feedtest-3", title="第三篇", content=f"正文 {keyword}", summary="摘要", level="licensed_full", minutes=3),
        _post("post-feedtest-linkonly", title="仅链接", content=f"{keyword} 不应被正文搜索命中", summary="摘要", level="link_only", minutes=4),
        _post("post-feedtest-pattern", title="百分比 100%_literal 标题", content="正文", summary="摘要", level="excerpt", minutes=5),
        _post("post-feedtest-wildcard", title="百分比 100Xliteral 标题", content="正文", summary="摘要", level="excerpt", minutes=6),
    ]
    session.add_all(rows)
    session.commit()

    first = analyst.get("/api/v1/feed", params={"q": keyword, "limit": 2})
    assert first.status_code == 200, first.text
    data = first.json()["data"]
    assert data["eventCount"] == 0 and data["postCount"] == 3 and data["total"] == 3
    assert [item["id"] for item in data["items"]] == ["post-feedtest-3", "post-feedtest-2"]
    assert data["nextCursor"]

    second = analyst.get("/api/v1/feed", params={"q": keyword, "limit": 2, "cursor": data["nextCursor"]})
    assert second.status_code == 200, second.text
    second_data = second.json()["data"]
    assert [item["id"] for item in second_data["items"]] == ["post-feedtest-1"]
    assert second_data["postCount"] == 3 and second_data["total"] == 3
    assert second_data["nextCursor"] is None
    assert all(item["id"] != "post-feedtest-linkonly" for item in data["items"] + second_data["items"])

    # LIKE wildcard characters in a user query must be treated literally; an unescaped
    # pattern would also match the post whose title contains "100Xliteral".
    literal = analyst.get("/api/v1/feed", params={"q": "100%_literal", "limit": 20})
    assert literal.status_code == 200, literal.text
    literal_data = literal.json()["data"]
    assert literal_data["postCount"] == 1
    assert [item["id"] for item in literal_data["items"]] == ["post-feedtest-pattern"]
    wildcard = analyst.get("/api/v1/feed", params={"q": "100Xliteral", "limit": 20})
    assert wildcard.status_code == 200
    assert [item["id"] for item in wildcard.json()["data"]["items"]] == ["post-feedtest-wildcard"]
