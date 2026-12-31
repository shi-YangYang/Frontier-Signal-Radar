"""Ingestion quality gate and taxonomy helpers.

This is deliberately conservative: it blocks obvious noise (placeholder titles,
promotional SEO/coupon spam, clickbait punctuation, malformed encoding) and lets a
source opt into stricter include/exclude keyword rules via ``Source.config.contentFilter``.
It is not a semantic truth judge; curating the source catalog remains the first line
of defence against low-signal feeds.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

VALID_CHANNELS = frozenset(("ai_dev", "hardtech", "product_business", "industry"))
PLACEHOLDER_TITLES = frozenset((
    "无标题", "untitled", "no title", "(no title)", "home", "about", "contact",
    "login", "sign in", "sign up", "subscribe", "privacy policy", "terms of service",
    "cookie policy", "all posts", "newsletter", "page not found", "404",
))

_SPAM_PATTERNS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r"\b(best deals?|deal of the day|coupon(?:s)?|promo code|discount code|giveaway|"
    r"black friday|cyber monday|gift guide|buy now|limited[- ]time offer|flash sale|affiliate)\b",
    r"(优惠券|领券|限时折扣|限时优惠|促销活动|抽奖|团购|好价|史低|白菜价|广告推广|带货|福利购)",
))
_CLICKBAIT_PATTERNS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r"[!?！？]{3,}",
    r"\b(you won'?t believe|this one trick|shocking|must see)\b",
    r"(震惊|疯传|你绝对想不到|不看后悔|速看)",
))
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_HTML_DOCUMENT = re.compile(r"(?is)<!doctype\b|<html\b|<head\b|<body\b|<\?xml\b")
_HTML_TAG = re.compile(r"(?is)<[a-z!/][^>]*>")


def source_taxonomy(source: Any) -> Dict[str, Any]:
    config = getattr(source, "config", None)
    config = config if isinstance(config, dict) else {}
    channel = config.get("channel")
    return {
        "category": config.get("category") if isinstance(config.get("category"), str) else None,
        "channel": channel if channel in VALID_CHANNELS else None,
        "subcategory": config.get("subcategory") if isinstance(config.get("subcategory"), str) else None,
        "qualityTier": config.get("qualityTier") if isinstance(config.get("qualityTier"), str) else None,
        "catalogId": config.get("catalogId") if isinstance(config.get("catalogId"), str) else None,
    }


def _strings(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item).strip().casefold() for item in value if isinstance(item, str) and str(item).strip())


def assess_item_quality(source: Any, item: Dict[str, Any]) -> Optional[str]:
    """Return a rejection reason code, or None when the item passes the gate."""
    title = str(item.get("title") or "").strip()
    normalized_title = re.sub(r"\s+", " ", title).strip()
    if not normalized_title or normalized_title.casefold() in PLACEHOLDER_TITLES:
        return "missing_title"
    if _HTML_DOCUMENT.search(normalized_title) or normalized_title.lstrip().startswith("<"):
        return "html_markup"
    if len(_HTML_TAG.findall(normalized_title)) >= 2 and len(normalized_title) >= 160:
        return "html_markup"
    if len(normalized_title) < 6:
        return "title_too_short"
    if "\ufffd" in normalized_title or _CONTROL_CHARS.search(normalized_title):
        return "encoding_corrupted"
    if not re.search(r"[A-Za-z0-9\u4e00-\u9fff]", normalized_title):
        return "title_no_text"

    summary = str(item.get("summary") or "")
    content = str(item.get("content") or "")
    blob = f"{normalized_title}\n{summary}\n{content}".casefold()
    for pattern in _SPAM_PATTERNS:
        if pattern.search(normalized_title) or pattern.search(summary):
            return "promotional_spam"
    for pattern in _CLICKBAIT_PATTERNS:
        if pattern.search(normalized_title):
            return "clickbait"

    config = getattr(source, "config", None)
    config = config if isinstance(config, dict) else {}
    content_filter = config.get("contentFilter")
    if isinstance(content_filter, dict):
        include_any = _strings(content_filter.get("includeAny") or content_filter.get("includeKeywords"))
        exclude_any = _strings(content_filter.get("excludeAny") or content_filter.get("excludeKeywords"))
        if exclude_any and any(term in blob for term in exclude_any):
            return "source_filter_exclude"
        if include_any and not any(term in blob for term in include_any):
            return "source_filter_miss"
    return None
