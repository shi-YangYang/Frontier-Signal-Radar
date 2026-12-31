from __future__ import annotations

from sqlalchemy import select

from app.models import Event, EventEvidence, Post, Source
from app.serializers import post_dict
from app.services import collect, content_quality


def _item(external_id: str, title: str, url: str, content: str = "正文内容") -> dict:
    return {"externalId": external_id, "title": title, "url": url, "content": content}


def _source(sid: str, *, channel: str, subcategory: str = "research", tier: str = "primary", content_filter=None) -> Source:
    config = {
        "channel": channel, "subcategory": subcategory, "qualityTier": tier,
        "catalogId": f"test-{sid}", "contentFilter": content_filter or {},
    }
    return Source(
        id=sid, name=f"Quality source {sid}", provider="rss",
        url=f"https://quality.example/{sid}/feed.xml", normalized_key=f"https://quality.example/{sid}/feed.xml",
        scope_id="company", rights="excerpt", config=config, cursor={},
    )


def test_quality_gate_rejects_obvious_noise_and_honours_source_filters():
    source = _source("quality-unit", channel="ai_dev")
    assert content_quality.assess_item_quality(source, _item("1", "OpenAI 发布新一代推理模型", "https://quality.example/1")) is None
    assert content_quality.assess_item_quality(source, _item("2", "Home", "https://quality.example/2")) == "missing_title"
    assert content_quality.assess_item_quality(source, _item("3", "AI 新品", "https://quality.example/3")) == "title_too_short"
    assert content_quality.assess_item_quality(source, _item("4", "Best deals on AI tools today", "https://quality.example/4")) == "promotional_spam"
    assert content_quality.assess_item_quality(source, _item("5", "AI breakthrough!!!!", "https://quality.example/5")) == "clickbait"
    assert content_quality.assess_item_quality(source, _item("6", "AI \ufffd 芯片研究", "https://quality.example/6")) == "encoding_corrupted"
    assert content_quality.assess_item_quality(source, _item("html-1", "<!DOCTYPE html>", "https://quality.example/html-1")) == "html_markup"
    assert content_quality.assess_item_quality(source, _item("html-2", "<html lang='en'><head><title>Page</title></head>", "https://quality.example/html-2")) == "html_markup"

    filtered = _source(
        "quality-filter", channel="ai_dev",
        content_filter={"includeAny": ["推理", "芯片"], "excludeAny": ["网络研讨会"]},
    )
    assert content_quality.assess_item_quality(filtered, _item("7", "新一代 AI 推理框架发布", "https://quality.example/7")) is None
    assert content_quality.assess_item_quality(filtered, _item("8", "大模型公司融资消息", "https://quality.example/8")) == "source_filter_miss"
    excluded = _item("9", "AI 推理芯片网络研讨会", "https://quality.example/9")
    assert content_quality.assess_item_quality(filtered, excluded) == "source_filter_exclude"


def test_ingest_applies_quality_gate_and_persists_taxonomy(backend, session):
    source = _source("src-quality-gate", channel="ai_dev", subcategory="research", tier="primary")
    session.add(source)
    session.commit()
    items = [
        _item("good-1", "OpenAI 发布新一代推理模型", "https://quality.example/good-1", "正文说明与数据"),
        _item("dup-2", "OpenAI 发布新一代推理模型", "https://quality.example/good-1", "相同链接重复条目"),
        _item("nav-3", "Home", "https://quality.example/nav-3"),
        _item("spam-4", "Best deals on AI tools today", "https://quality.example/spam-4"),
        _item("short-5", "AI 新品", "https://quality.example/short-5"),
        _item("bad-6", "AI \ufffd 芯片研究", "https://quality.example/bad-6"),
    ]
    result = collect.ingest_items(session, source=source, items=items, historical=True, suppress_delivery=True)
    session.commit()

    assert result["createdPosts"] == 1
    assert result["eventsCreated"] == 1
    assert result["rejectedByQuality"] == 5
    assert result["qualityRejections"] == {
        "duplicate_in_batch": 1, "missing_title": 1, "promotional_spam": 1,
        "title_too_short": 1, "encoding_corrupted": 1,
    }
    rows = session.scalars(select(Post).where(Post.source_id == source.id)).all()
    assert len(rows) == 1
    post = rows[0]
    events = session.scalars(select(Event).where(Event.title == "OpenAI 发布新一代推理模型")).all()
    assert len(events) == 1
    assert events[0].verification == "pending" and events[0].status == "active"
    assert session.scalar(select(EventEvidence.id).where(EventEvidence.event_id == events[0].id)) is not None
    assert post.raw["channel"] == "ai_dev" and post.raw["subcategory"] == "research"
    assert post.raw["qualityTier"] == "primary" and post.raw["catalogId"] == "test-src-quality-gate"
    assert post.raw["qualityGate"] == "basic-v2"
    payload = post_dict(session, post)
    assert payload["channel"] == "ai_dev" and payload["subcategory"] == "research"
    assert payload["sourceTier"] == "primary" and payload["catalogId"] == "test-src-quality-gate"


def test_posts_feed_and_events_filter_by_content_channel(analyst, eng, session, backend):
    ai_source = _source("src-quality-ai", channel="ai_dev")
    hard_source = _source("src-quality-hard", channel="hardtech", subcategory="chips", tier="specialist")
    session.add_all([ai_source, hard_source])
    session.commit()
    ai_result = collect.ingest_items(session, source=ai_source, items=[
        _item("ai-1", "OpenAI 发布新一代推理模型", "https://quality.example/ai-1"),
        _item("ai-2", "AI 推理框架更新与性能对比", "https://quality.example/ai-2"),
    ], historical=True)
    hard_result = collect.ingest_items(session, source=hard_source, items=[
        _item("hard-1", "先进半导体封装技术取得突破", "https://quality.example/hard-1"),
    ], historical=True)
    session.commit()
    assert ai_result["createdPosts"] == 2 and hard_result["createdPosts"] == 1

    ai_posts = analyst.get("/api/v1/posts", params={"channel": "ai_dev", "limit": 100})
    assert ai_posts.status_code == 200, ai_posts.text
    ai_payload = ai_posts.json()["data"]
    ai_post_ids = set(session.scalars(select(Post.id).where(Post.source_id == ai_source.id)).all())
    assert all(item["channel"] == "ai_dev" for item in ai_payload["items"])
    assert ai_post_ids <= {item["id"] for item in ai_payload["items"]}
    assert all(item["id"] != "hard-1" for item in ai_payload["items"])

    hard_posts = analyst.get("/api/v1/posts", params={"channel": "hardtech", "limit": 100})
    assert hard_posts.status_code == 200
    hard_post_id = session.scalar(select(Post.id).where(Post.source_id == hard_source.id))
    assert [item["id"] for item in hard_posts.json()["data"]["items"]] == [hard_post_id]
    assert all(item["channel"] == "hardtech" for item in hard_posts.json()["data"]["items"])

    bad_channel = analyst.get("/api/v1/posts", params={"channel": "random"})
    assert bad_channel.status_code == 422
    assert analyst.get("/api/v1/feed", params={"channel": "random"}).status_code == 422

    # Cursor pagination over the filtered post set must be stable and stay inside the channel.
    first = analyst.get("/api/v1/posts", params={"channel": "ai_dev", "limit": 1})
    assert first.status_code == 200 and first.json()["data"]["nextCursor"]
    first_id = first.json()["data"]["items"][0]["id"]
    second = analyst.get("/api/v1/posts", params={"channel": "ai_dev", "limit": 1, "cursor": first.json()["data"]["nextCursor"]})
    assert second.status_code == 200, second.text
    assert second.json()["data"]["items"][0]["id"] != first_id
    assert second.json()["data"]["items"][0]["channel"] == "ai_dev"

    ai_events = analyst.get("/api/v1/events", params={"channel": "ai_dev", "limit": 50})
    assert ai_events.status_code == 200
    ai_event_items = ai_events.json()["data"]["items"]
    assert ai_event_items and all("ai_dev" in item["channels"] for item in ai_event_items)
    assert all(item["id"] != "evt-5" for item in ai_event_items)
    no_hard_events = analyst.get("/api/v1/events", params={"channel": "hardtech", "limit": 50})
    assert no_hard_events.status_code == 200
    hard_event_items = no_hard_events.json()["data"]["items"]
    assert any(item["title"] == "先进半导体封装技术取得突破" for item in hard_event_items)
    assert all(item["id"] != "evt-5" and "hardtech" in item["channels"] for item in hard_event_items)

    # evt-5 is restricted to eng's project; eng should find it under hardtech, analyst must not.
    eng_hard_events = eng.get("/api/v1/events", params={"channel": "hardtech", "limit": 50})
    assert eng_hard_events.status_code == 200
    assert any(item["id"] == "evt-5" and "hardtech" in item["channels"] for item in eng_hard_events.json()["data"]["items"])

    feed = analyst.get("/api/v1/feed", params={"channel": "ai_dev", "limit": 100})
    assert feed.status_code == 200, feed.text
    feed_items = feed.json()["data"]["items"]
    assert feed_items and all(item["channel"] == "ai_dev" for item in feed_items)
    hard_feed = analyst.get("/api/v1/feed", params={"channel": "hardtech", "limit": 100})
    assert hard_feed.status_code == 200
    assert [item["id"] for item in hard_feed.json()["data"]["items"]].count(hard_post_id) == 1
