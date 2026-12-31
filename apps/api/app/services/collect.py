from __future__ import annotations

import hashlib
import html as html_lib
import ipaddress
import re
import socket
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session as DBSession

from ..config import get_settings
from ..models import Event, EventEvidence, EventRevision, Evidence, Post, PostRevision, SearchChunk, Source
from . import scoring
from .content_quality import assess_item_quality, source_taxonomy
from .search import tokenize


class CollectError(ValueError):
    pass


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_url(url: str) -> str:
    """Strip only tracking params, keep identity-defining params."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(url.strip())
    tracking = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "gclid", "fbclid", "spm"}
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k.lower() not in tracking]
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, urlencode(query), ""))


def _parse_date(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except Exception:
            return None
    text = value.strip()
    try:
        from email.utils import parsedate_to_datetime

        dt = parsedate_to_datetime(text)
    except Exception:
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except Exception:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_rss(xml_text: str, base_url: str = "") -> list[dict]:
    try:
        root = ET.fromstring(xml_text)
    except Exception as exc:
        raise CollectError("RSS/Atom 内容无法解析。") from exc
    items: list[dict] = []
    ns = {"atom": "http://www.w3.org/2005/Atom"}

    def text_of(node: ET.Element, tag: str) -> str:
        child = node.find(tag)
        return (child.text or "").strip() if child is not None and child.text else ""

    # RSS 2.0 / RSS 1.0 (RDF) — match by local name so RDF namespaces work.
    rss_items = [node for node in root.iter() if str(node.tag).rsplit("}", 1)[-1] == "item"]
    for item in rss_items:
        children: dict = {}
        for child in list(item):
            children.setdefault(str(child.tag).rsplit("}", 1)[-1], child)

        def child_text(*names: str) -> str:
            for name in names:
                node = children.get(name)
                if node is not None and node.text:
                    return node.text.strip()
            return ""

        title = child_text("title") or "无标题"
        link = child_text("link")
        guid = child_text("guid") or link or title
        description = child_text("description", "encoded", "summary")
        published = child_text("pubDate", "date", "published")
        items.append({
            "externalId": guid,
            "title": title,
            "url": urljoin(base_url, link) if link else base_url,
            "content": description,
            "publishedAt": _parse_date(published),
            "originFamily": urlparse(link or base_url).netloc or "rss",
        })
    if items:
        return items
    # Atom
    def find_first(node: ET.Element, *names: str) -> Optional[ET.Element]:
        for name in names:
            found = node.find(name, ns) if name.startswith("atom:") else node.find(name)
            if found is not None:
                return found
        return None

    atom_entries = root.findall(".//atom:entry", ns)
    if not atom_entries:
        atom_entries = root.findall(".//entry")
    for entry in atom_entries:
        title_node = find_first(entry, "atom:title", "title")
        title = "".join(title_node.itertext()).strip() if title_node is not None else "无标题"
        link_nodes = entry.findall("atom:link", ns) or entry.findall("link")
        link_node = next((n for n in link_nodes if n.get("rel", "alternate") == "alternate"), link_nodes[0] if link_nodes else None)
        link = link_node.get("href", "") if link_node is not None else ""
        id_node = find_first(entry, "atom:id", "id")
        guid = (id_node.text or "").strip() if id_node is not None else link or title
        summary_node = find_first(entry, "atom:summary", "summary")
        content_node = find_first(entry, "atom:content", "content")
        body_node = content_node if content_node is not None else summary_node
        content = "".join(body_node.itertext()).strip() if body_node is not None else ""
        published_node = find_first(entry, "atom:published", "published", "atom:updated", "updated")
        published = published_node.text if published_node is not None else None
        items.append({
            "externalId": guid,
            "title": title,
            "url": urljoin(base_url, link) if link else base_url,
            "content": content,
            "publishedAt": _parse_date(published),
            "originFamily": urlparse(link or base_url).netloc or "atom",
        })
    if not items:
        raise CollectError("RSS/Atom 中未找到条目。")
    return items


def parse_json_api(text: str) -> list[dict]:
    import json

    try:
        payload = json.loads(text)
    except Exception as exc:
        raise CollectError("JSON API 内容无法解析。") from exc
    if isinstance(payload, dict):
        rows = payload.get("items") or payload.get("hits") or payload.get("results") or payload.get("data") or payload.get("jobs")
    else:
        rows = payload
    if not isinstance(rows, list):
        raise CollectError("JSON API 需要 items 数组。")
    items = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        # Skip metadata-only entries (e.g. RemoteOK's first legal notice row).
        if not any(row.get(k) for k in ("title", "position", "full_name", "headline", "paper", "id")):
            continue
        # Hugging Face Daily Papers wrap each entry in {"paper": {...}}.
        paper = row.get("paper") if isinstance(row.get("paper"), dict) else None
        source_row = paper or row
        title = str(
            source_row.get("title") or row.get("title") or row.get("position") or row.get("full_name")
            or row.get("headline") or "无标题"
        )
        external_id = str(
            source_row.get("id") or row.get("id") or row.get("objectID") or row.get("externalId")
            or row.get("full_name") or row.get("url") or title
        )
        url = str(
            source_row.get("url") or row.get("url") or row.get("link") or row.get("html_url")
            or row.get("absolute_url") or row.get("jobUrl") or ""
        )
        if paper is not None and paper.get("id"):
            url = url or f"https://huggingface.co/papers/{paper['id']}"
        content = (
            source_row.get("summary") or source_row.get("content") or source_row.get("abstract")
            or row.get("story_text") or row.get("summary") or row.get("content") or row.get("description")
            or row.get("descriptionHtml") or row.get("description_html") or row.get("content_html") or ""
        )
        if isinstance(content, dict) or isinstance(content, list):
            content = str(content)
        content = re.sub(r"<[^>]+>", " ", str(content))
        content = re.sub(r"\s+", " ", content).strip()
        if row.get("full_name"):
            stars = row.get("stargazers_count")
            language = row.get("language")
            content = f"{content} [{language or 'unknown'}; stars={stars if stars is not None else '?'}]".strip()
        published_raw = (
            source_row.get("publishedAt") or source_row.get("published_at") or source_row.get("published")
            or row.get("publishedAt") or row.get("published_at") or row.get("date") or row.get("published_date")
            or row.get("updated_at") or row.get("updatedAt") or row.get("pushed_at") or row.get("created_at")
        )
        published_at = _parse_date(published_raw)
        if published_at is None and isinstance(row.get("created_at_i"), (int, float)):
            published_at = datetime.fromtimestamp(float(row["created_at_i"]), tz=timezone.utc)
        items.append({
            "externalId": external_id,
            "title": title,
            "url": url,
            "content": content,
            "publishedAt": published_at,
            "originFamily": str(row.get("originFamily") or row.get("origin_family") or external_id),
        })
    if not items:
        raise CollectError("JSON API 未返回条目。")
    return items


def parse_web_diff(old_text: str, new_text: str, url: str = "") -> list[dict]:
    if re.search(r"(?is)<!doctype\b|<html\b|<body\b", new_text):
        # Whole HTML documents are not meaningful line-level changes. The caller
        # still stores the new snapshot, and no HTML boilerplate is ingested.
        return []
    old_lines = [l.strip() for l in old_text.splitlines() if l.strip()]
    new_lines = [l.strip() for l in new_text.splitlines() if l.strip()]
    old_set = set(old_lines)
    changed = [l for l in new_lines if l not in old_set]
    if not changed:
        return []
    title = clean_title_text(changed[0])
    if len(title) < 6:
        return []
    return [{
        "externalId": fingerprint("\n".join(changed))[:32],
        "title": title[:180],
        "url": url,
        "content": "\n".join(changed)[:2000],
        "publishedAt": datetime.now(timezone.utc),
        "originFamily": urlparse(url).netloc or "web_diff",
    }]


def clean_title_text(value: Any) -> str:
    """Decode HTML entities, strip inline markup, and reject full HTML documents."""
    text = html_lib.unescape(str(value or ""))
    if re.search(r"(?is)<!doctype\b|<html\b|<head\b|<body\b|<\?xml\b", text):
        return ""
    text = re.sub(r"(?is)<(script|style)\b[^>]*>.*?</\1>", " ", text)
    text = re.sub(r"(?s)<!--.*?-->", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalize_item(raw: dict, index: int = 0) -> dict:
    title = clean_title_text(raw.get("title")) or "无标题"
    url = str(raw.get("url") or "").strip()
    content = str(raw.get("content") or "").strip()
    external_id = str(raw.get("externalId") or url or f"{title}#{index}")
    published = raw.get("publishedAt")
    if isinstance(published, str):
        published = _parse_date(published)
    if published is not None and published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    now = datetime.now(timezone.utc)
    estimated = published is None
    if published is None:
        published = now
    if published > now + timedelta(days=1):
        raise CollectError(f"未来异常日期：{published.isoformat()}")
    return {
        "externalId": external_id[:512],
        "title": title[:500],
        "url": canonical_url(url) if url else "",
        "content": content[:20000],
        "publishedAt": published,
        "publishedEstimated": estimated,
        "originFamily": str(raw.get("originFamily") or urlparse(url).netloc or "unknown")[:128],
        "language": str(raw.get("language") or ("zh" if re.search(r"[\u4e00-\u9fff]", title) else "en"))[:16],
    }


@lru_cache(maxsize=1)
def _catalog_hosts() -> frozenset[str]:
    """Hosts explicitly shipped in the checked-in source catalog."""
    try:
        from .source_catalog import load_catalog

        data = load_catalog()
    except Exception:
        return frozenset()
    hosts: set[str] = set()
    for item in data.get("sources") or []:
        for raw_url in (item.get("url"), item.get("homepage")):
            try:
                host = urlparse(str(raw_url or "")).hostname
            except Exception:
                host = None
            if host:
                hosts.add(host.lower())
        for extra in item.get("extraAllowlistHosts") or []:
            value = str(extra).strip().lower()
            if value:
                hosts.add(value)
    return frozenset(hosts)


def _host_allowed(hostname: str, *, allow_catalog: bool = False) -> bool:
    settings = get_settings()
    allow = set(settings.allowed_hosts)
    if allow and (hostname in allow or any(hostname.endswith("." + a) for a in allow)):
        return True
    if allow_catalog and settings.allow_catalog_hosts and hostname.lower() in _catalog_hosts():
        return True
    return False


def guard_outbound_url(url: str, *, allow_catalog: bool = False) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise CollectError("仅支持 http/https 地址。")
    host = parsed.hostname or ""
    if not host:
        raise CollectError("URL 缺少主机名。")
    if not _host_allowed(host, allow_catalog=allow_catalog):
        raise CollectError("目标地址不在出站白名单内。")
    # Resolve and reject private/metadata addresses unless explicitly allowlisted.
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443)
    except Exception as exc:
        raise CollectError("无法解析目标主机。") from exc
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_multicast or addr.is_reserved:
            if host not in get_settings().allowed_hosts:
                raise CollectError("禁止访问内网或元数据地址。")


BROWSER_PROFILES = {
    "chrome-mac": {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "sec-ch-ua": '"Chromium";v="131", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"macOS"',
    },
    "chrome-win": {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        "sec-ch-ua": '"Chromium";v="131", "Not_A Brand";v="24"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
    },
    "firefox": {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:133.0) Gecko/20100101 Firefox/133.0",
    },
    "safari": {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
    },
}
PROFILE_NAMES = ["chrome-mac", "chrome-win", "firefox", "safari"]
FORBIDDEN_CUSTOM_HEADERS = {"host", "authorization", "cookie", "content-length", "transfer-encoding"}


def build_request_headers(
    url: str,
    *,
    headers: Optional[dict] = None,
    profile: Optional[str] = None,
    attempt: int = 0,
    referer: Optional[str] = None,
) -> dict:
    """Build browser-like request headers; custom headers cannot override auth/cookie/host."""
    parsed = urlparse(url)
    if profile in BROWSER_PROFILES:
        chosen = profile
    elif profile == "rotate" or profile is None:
        digest = int(hashlib.sha256(url.encode()).hexdigest()[:8], 16)
        chosen = PROFILE_NAMES[(digest + attempt) % len(PROFILE_NAMES)]
    else:
        chosen = "chrome-mac"
    result = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.7",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,en-US;q=0.7",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin" if referer else "none",
        "Upgrade-Insecure-Requests": "1",
        "Referer": referer or f"{parsed.scheme}://{parsed.netloc}/",
    }
    result.update(BROWSER_PROFILES[chosen])
    for key, value in (headers or {}).items():
        if not isinstance(key, str) or not isinstance(value, (str, int, float)):
            continue
        if key.strip().lower() in FORBIDDEN_CUSTOM_HEADERS:
            continue
        result[key.strip()] = str(value)
    return result


def fetch_text(
    url: str,
    *,
    timeout: float = 10.0,
    max_bytes: int = 2_000_000,
    headers: Optional[dict] = None,
    profile: Optional[str] = "rotate",
) -> str:
    import httpx
    import time

    last_error: Optional[Exception] = None
    for attempt in range(3):
        try:
            current = url
            redirects = 0
            with httpx.Client(timeout=timeout, follow_redirects=False) as client:
                while redirects < 5:
                    guard_outbound_url(current, allow_catalog=True)
                    request_headers = build_request_headers(
                        current, headers=headers, profile=profile, attempt=attempt + redirects,
                        referer=url if redirects > 0 else None,
                    )
                    resp = client.get(current, headers=request_headers)
                    if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                        raise httpx.HTTPStatusError("upstream temporary error", request=resp.request, response=resp)
                    if resp.is_redirect:
                        location = resp.headers.get("location")
                        if not location:
                            raise CollectError("重定向缺少目标地址。")
                        current = urljoin(current, location)
                        redirects += 1
                        continue
                    resp.raise_for_status()
                    content = resp.content
                    if len(content) > max_bytes:
                        raise CollectError("响应体积超过限制。")
                    return content.decode(resp.encoding or "utf-8", errors="replace")
            raise CollectError("重定向次数超过限制。")
        except httpx.HTTPStatusError as exc:
            # Retry only transient server statuses; 4xx (except 429) fail fast.
            if exc.response.status_code not in (429, 500, 502, 503, 504):
                raise
            last_error = exc
            if attempt < 2:
                time.sleep(0.6 * (attempt + 1))
                continue
            raise
        except (httpx.TransportError, httpx.TimeoutException) as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(0.6 * (attempt + 1))
                continue
            raise
    if isinstance(last_error, httpx.HTTPStatusError):
        raise last_error
    raise CollectError("抓取失败。") from last_error


def preview_source(
    provider: str, url: str, *, sample: Optional[str] = None, fallback: Optional[str] = None,
    headers: Optional[dict] = None, profile: Optional[str] = "rotate", max_bytes: int = 2_000_000,
) -> dict:
    """Dry-run preview: parses up to 3 items and never writes state."""
    if provider == "manual":
        raw_items = [{"externalId": url, "title": url, "url": url, "content": sample or ""}]
    else:
        text = sample
        if text is None:
            if provider == "web_diff":
                text = fallback if fallback is not None else fetch_text(url, headers=headers, profile=profile, max_bytes=max_bytes)
                raw_items = parse_web_diff(fallback or "", text, url)
            else:
                text = fetch_text(url, headers=headers, profile=profile, max_bytes=max_bytes)
                raw_items = parse_rss(text, url) if provider == "rss" else parse_json_api(text)
        else:
            if provider == "rss":
                raw_items = parse_rss(text, url)
            elif provider == "json_api":
                raw_items = parse_json_api(text)
            elif provider == "web_diff":
                raw_items = parse_web_diff(fallback or "", text, url)
            else:
                raise CollectError("不支持的 provider。")
    normalized = [normalize_item(item, i) for i, item in enumerate(raw_items)]
    return {
        "provider": provider,
        "url": url,
        "count": len(raw_items),
        "sample": normalized[:3],
        "dryRun": True,
        "written": 0,
    }


def apply_history_window(items: list[dict], *, now: Optional[datetime] = None, days: int = 7, limit: int = 100) -> tuple[list[dict], int]:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)

    def in_window(item: dict) -> bool:
        ts = item.get("publishedAt")
        if ts is None:
            return True
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts >= cutoff

    eligible = sorted(items, key=lambda i: i.get("publishedAt") or now, reverse=True)
    inside = [i for i in eligible if in_window(i)][:limit]
    outside_count = max(0, len(eligible) - len(inside))
    return inside, outside_count


def ingest_items(
    db: DBSession,
    *,
    source: Source,
    items: list[dict],
    historical: bool = False,
    suppress_delivery: bool = True,
) -> dict:
    """Write posts/revisions/evidence/search chunks atomically (caller commits)."""
    now = datetime.now(timezone.utc)
    created_posts = 0
    updated_revisions = 0
    skipped = 0
    events_created = 0
    rejected_by_quality = 0
    quality_rejections: dict[str, int] = {}
    seen_in_batch: set[str] = set()
    taxonomy = source_taxonomy(source)

    def reject(reason: str) -> None:
        nonlocal rejected_by_quality
        rejected_by_quality += 1
        quality_rejections[reason] = quality_rejections.get(reason, 0) + 1

    for idx, item in enumerate(items):
        normalized = normalize_item(item, idx)
        batch_key = normalized["url"] or f"ext:{normalized['externalId']}"
        if batch_key and batch_key in seen_in_batch:
            reject("duplicate_in_batch")
            continue
        quality_reason = assess_item_quality(source, normalized)
        if quality_reason is not None:
            reject(quality_reason)
            continue
        seen_in_batch.add(batch_key)
        dedupe_key = fingerprint(f"{source.id}:{normalized['externalId']}")
        existing = db.scalar(select(Post).where(Post.dedupe_key == dedupe_key))
        content_fp = fingerprint(f"{normalized['title']}\n{normalized['content']}")
        if existing is not None:
            if taxonomy["channel"] or taxonomy["subcategory"] or taxonomy["qualityTier"]:
                existing.raw = {**dict(existing.raw or {}), **taxonomy, "qualityGate": "basic-v2"}
            if existing.fingerprint != content_fp:
                existing.current_rev += 1
                existing.fingerprint = content_fp
                existing.title = normalized["title"]
                existing.content = normalized["content"]
                existing.updated_at = now
                rev = PostRevision(
                    post_id=existing.id,
                    rev=existing.current_rev,
                    title=normalized["title"],
                    content=normalized["content"],
                    summary=existing.summary,
                    fingerprint=content_fp,
                    change_reason="content_changed",
                    published_at=existing.published_at,
                )
                db.add(rev)
                db.flush()
                _ensure_evidence(db, existing, rev, source)
                updated_revisions += 1
            else:
                skipped += 1
            continue
        post = Post(
            source_id=source.id,
            scope_id=source.scope_id,
            classification=source.classification,
            external_id=normalized["externalId"],
            canonical_url=normalized["url"] or source.url,
            dedupe_key=dedupe_key,
            language=normalized["language"],
            title=normalized["title"],
            content=normalized["content"] if source.rights != "link_only" else "",
            content_level=source.rights,
            summary=normalized["content"][:280] if normalized["content"] and source.rights != "link_only" else None,
            fingerprint=content_fp,
            published_at=normalized["publishedAt"],
            published_estimated=normalized["publishedEstimated"],
            observed_at=now,
            is_historical=historical,
            origin_family=normalized["originFamily"],
            current_rev=1,
            status="active",
            raw={"provider": source.provider, **taxonomy, "qualityGate": "basic-v2"},
        )
        db.add(post)
        db.flush()
        rev = PostRevision(
            post_id=post.id,
            rev=1,
            title=post.title,
            content=post.content,
            summary=post.summary,
            fingerprint=content_fp,
        )
        db.add(rev)
        db.flush()
        evidence = _ensure_evidence(db, post, rev, source)
        if _ensure_event_for_post(db, post, rev, source, evidence, now=now):
            events_created += 1
        created_posts += 1
    # Backfills/historical imports must not advance the source's main polling watermark or
    # pretend the live source just succeeded. Only routine ingestion advances cursors.
    if historical:
        cursor = dict(source.cursor or {})
        cursor["lastBackfillAt"] = now.isoformat()
        cursor["lastBackfillCount"] = len(items)
        cursor["suppressDelivery"] = True
        source.cursor = cursor
        source.last_run_at = now
    else:
        source.cursor = {"lastRunAt": now.isoformat(), "items": len(items), "suppressDelivery": suppress_delivery}
        source.last_run_at = now
        source.last_ok_at = now
        source.last_error = None
        source.consecutive_failures = 0
    return {
        "createdPosts": created_posts,
        "updatedRevisions": updated_revisions,
        "skipped": skipped,
        "eventsCreated": events_created,
        "rejectedByQuality": rejected_by_quality,
        "qualityRejections": quality_rejections,
        "suppressDelivery": suppress_delivery,
    }


def _ensure_evidence(db: DBSession, post: Post, rev: PostRevision, source: Source) -> Optional[Evidence]:
    existing = db.scalar(select(Evidence).where(Evidence.post_revision_id == rev.id))
    if existing is not None:
        return existing
    ev = Evidence(
        post_revision_id=rev.id,
        post_id=post.id,
        origin_family=post.origin_family or source.name,
        locator="content",
        quote=None if post.content_level == "link_only" else (post.summary or post.content[:500] or post.title),
        rights=post.content_level,
        status="active",
        scope_id=post.scope_id,
        classification=post.classification,
        digest=rev.fingerprint,
    )
    db.add(ev)
    db.flush()
    text_parts = [post.title]
    if post.content_level != "link_only":
        text_parts.append(post.summary or "")
        if post.content_level == "licensed_full":
            text_parts.append(post.content[:5000])
    text = " ".join(p for p in text_parts if p)
    chunk = SearchChunk(
        object_type="post",
        object_id=post.id,
        revision=rev.rev,
        scope_id=post.scope_id,
        classification=post.classification,
        content_level=post.content_level,
        text=text,
        tokens=" ".join(tokenize(text)),
    )
    db.add(chunk)
    db.flush()
    return ev


def _infer_change_type(title: str) -> str:
    text = title.casefold()
    if any(word in text for word in ("price", "pricing", "cost", "价格", "定价", "降价", "涨价", "费用")):
        return "price_change"
    if any(word in text for word in ("shutdown", "关停", "停产", "停止服务", "下线")):
        return "shutdown"
    if any(word in text for word in ("paper", "research", "study", "arxiv", "论文", "研究", "发现")):
        return "major_research"
    if any(word in text for word in ("launch", "release", "announce", "发布", "推出", "上线", "开源")):
        return "official_release"
    if any(word in text for word in ("funding", "acquisition", "partner", "融资", "收购", "并购", "合作")):
        return "integration"
    return "opinion"


def _ensure_event_for_post(
    db: DBSession,
    post: Post,
    rev: PostRevision,
    source: Source,
    evidence: Optional[Evidence],
    *,
    now: Optional[datetime] = None,
) -> Optional[str]:
    """Create one collected Event for a post when it has no linked event yet."""
    if evidence is None:
        return None
    linked = db.scalar(
        select(EventEvidence.id)
        .join(Evidence, EventEvidence.evidence_id == Evidence.id)
        .where(Evidence.post_id == post.id)
        .limit(1)
    )
    if linked is not None:
        return None
    moment = now or datetime.now(timezone.utc)
    change_type = _infer_change_type(post.title)
    summary = post.summary or ""
    if not summary and post.content_level != "link_only" and post.content:
        summary = post.content[:500]
    summary = summary[:2000]
    published = post.published_at or post.observed_at or moment
    if published.tzinfo is None:
        published = published.replace(tzinfo=timezone.utc)
    hours_since = max(0.0, (moment - published).total_seconds() / 3600.0)
    config = source.config if isinstance(source.config, dict) else {}
    evidence_quality = scoring.score_evidence_quality([{
        "id": evidence.id,
        "origin_family": post.origin_family or source.name,
        "status": evidence.status,
        "rights": post.content_level,
        "quote": evidence.quote,
        "locator": evidence.locator,
        "primary": config.get("qualityTier") == "primary",
    }])
    score, components = scoring.score_importance(
        evidence_quality=evidence_quality,
        change_type=change_type,
        novelty=1.0,
        hours_since_change=hours_since,
        conflict=False,
    )
    event = Event(
        scope_id=post.scope_id,
        classification=post.classification,
        owner_id=None,
        subject=source.name[:255],
        action=change_type[:80],
        object=post.title[:512],
        subject_entity_id=None,
        title=post.title,
        headline=post.title[:500],
        summary=summary,
        verification="pending",
        status="active",
        score=float(score),
        score_components=components,
        scoring_version=scoring.SCORING_VERSION,
        occurred_at=post.published_at,
        effective_at=None,
        first_published_at=post.published_at or post.observed_at,
        occurred_estimated=bool(post.published_estimated),
        current_rev=1,
        change_type=change_type,
        source_kind="collected",
    )
    db.add(event)
    db.flush()
    event_revision = EventRevision(
        event_id=event.id,
        rev=1,
        headline=post.title[:500],
        summary=summary,
        facts=[],
        unresolved=[],
        status="pending",
        score=float(score),
        score_components=components,
        verification="pending",
        change_reason="auto_ingested",
        created_by=None,
    )
    db.add(event_revision)
    db.flush()
    db.add(
        EventEvidence(
            event_id=event.id,
            event_revision_id=event_revision.id,
            evidence_id=evidence.id,
            assertion=post.title[:500],
            stance="support",
            locator="content",
        )
    )
    text = f"{post.title} {summary}".strip()
    db.add(
        SearchChunk(
            object_type="event",
            object_id=event.id,
            revision=event.current_rev,
            scope_id=post.scope_id,
            classification=post.classification,
            content_level="link_only" if post.content_level == "link_only" else "excerpt",
            text=text,
            tokens=" ".join(tokenize(text)),
        )
    )
    db.flush()
    return event.id


def backfill_missing_events(db: Optional[DBSession] = None, *, limit: int = 2000) -> int:
    """Create events for previously ingested active posts that have no EventEvidence yet."""
    from ..db import SessionLocal

    own_session = db is None
    session = db or SessionLocal()
    created = 0
    try:
        posts = session.scalars(
            select(Post).where(Post.status == "active").order_by(Post.created_at.desc()).limit(max(1, limit) * 4)
        ).all()
        moment = datetime.now(timezone.utc)
        for post in posts:
            if created >= limit:
                break
            linked = session.scalar(
                select(EventEvidence.id)
                .join(Evidence, EventEvidence.evidence_id == Evidence.id)
                .where(Evidence.post_id == post.id)
                .limit(1)
            )
            if linked is not None:
                continue
            source = session.get(Source, post.source_id)
            if source is None:
                continue
            rev = session.scalar(
                select(PostRevision).where(PostRevision.post_id == post.id, PostRevision.rev == post.current_rev)
            )
            if rev is None:
                continue
            evidence = session.scalar(select(Evidence).where(Evidence.post_revision_id == rev.id))
            if evidence is None:
                continue
            if _ensure_event_for_post(session, post, rev, source, evidence, now=moment):
                created += 1
        if created:
            session.commit()
        return created
    except Exception:
        session.rollback()
        raise
    finally:
        if own_session:
            session.close()


def record_source_failure(db: DBSession, source: Source, error: str) -> None:
    source.consecutive_failures += 1
    source.last_error = error[:1000]
    source.last_run_at = datetime.now(timezone.utc)
    if source.consecutive_failures >= source.health_threshold:
        source.state = "error"
