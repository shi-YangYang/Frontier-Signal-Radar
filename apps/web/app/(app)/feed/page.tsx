"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  BellRing,
  ExternalLink,
  FileText,
  FilterX,
  Newspaper,
  Radio,
  RefreshCw,
  RotateCcw,
} from "lucide-react";
import { useSession } from "@/components/providers";
import {
  CARD_TARGET_CLASS,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Tabs,
  TabsList,
  TabsTrigger,
  toast,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import {
  EmptyState,
  ErrorState,
  InlineAlert,
  LoadingState,
  StatusBadge,
} from "@/components/ui/feedback";
import { EventCard } from "@/components/ui/event-card";
import { FieldSelect } from "@/components/ui/form";
import { PageHeader, PageStack, Toolbar } from "@/components/ui/page";
import { get, isAbortError, toApiError, withQuery, type ApiError } from "@/lib/api";
import { fmtDateTime, fmtNumber, fmtRelative, safeExternalUrl } from "@/lib/format";
import { CONTENT_CHANNEL_LABELS, contentChannelLabel, rightsLabel } from "@/lib/labels";
import {
  listOf,
  listTotal,
  nextCursorOf,
  normalizeEvents,
  optionalNumber,
  optionalText,
  toRecord,
  toText,
  type AnyRecord,
  type EventItem,
} from "@/lib/normalize";
import { cn } from "@/lib/ui";

type FeedTab = "events" | "posts";

type FeedListState<T> = {
  key: string;
  items: T[];
  total: number;
  nextCursor: string | null;
};

const SORT_OPTIONS = [
  { value: "latest", label: "最新" },
  { value: "score", label: "重要性" },
];

const FOLLOW_OPTIONS = [
  { value: "all", label: "全部" },
  { value: "followed", label: "仅关注" },
];

const VIEW_OPTIONS = [
  { value: "all", label: "所有范围" },
  { value: "team", label: "团队推荐" },
];

const VERIFICATION_OPTIONS = [
  { value: "all", label: "全部状态" },
  { value: "verified", label: "已核实" },
  { value: "pending", label: "待核" },
  { value: "disputed", label: "存在分歧" },
  { value: "withdrawn", label: "已撤回" },
];

const RANGE_OPTIONS = [
  { value: "all", label: "全部时间" },
  { value: "24h", label: "最近 24 小时" },
  { value: "7d", label: "最近 7 天" },
  { value: "30d", label: "最近 30 天" },
];

const SCORE_OPTIONS = [
  { value: "all", label: "全部重要性" },
  { value: "75", label: "I ≥ 75" },
  { value: "60", label: "I ≥ 60" },
];

const CHANNEL_FILTER_OPTIONS = [
  { value: "all", label: "全部频道" },
  ...Object.entries(CONTENT_CHANNEL_LABELS).map(([value, label]) => ({ value, label })),
];

function PostCard({ post }: { post: AnyRecord }) {
  const id = toText(post.id);
  const title = toText(post.title ?? post.headline, "未命名资讯");
  const url = safeExternalUrl(post.canonicalUrl ?? post.canonical_url ?? post.url);
  const sourceRecord = toRecord(post.source);
  const sourceName = toText(
    sourceRecord.name ?? post.sourceName ?? post.source_name ?? post.sourceId ?? post.source_id,
    "来源未知",
  );
  const level = toText(post.contentLevel ?? post.content_level ?? post.rights ?? post.license);
  const linkOnly = level === "link_only";
  const excerpt = linkOnly
    ? ""
    : toText(post.summary ?? post.excerpt ?? post.content ?? "").trim();
  const publishedAt = post.publishedAt ?? post.published_at ?? post.observedAt ?? post.observed_at;
  const observedAt = post.observedAt ?? post.observed_at;
  const eventId = optionalText(post.eventId ?? post.event_id);
  const status = toText(post.status);
  const channel = toText(post.channel);

  const titleNode = (
    <CardTitle
      as="h3"
      className="line-clamp-2 text-[15px] font-semibold leading-6 text-foreground transition-colors group-hover:text-[var(--primary)]"
    >
      {title}
    </CardTitle>
  );

  return (
    <Card size="compact" interactive className="group relative gap-3 overflow-hidden py-4">
      <CardHeader className="gap-2 px-4">
        <div className="flex flex-wrap items-center gap-2">
          <span className="chip border-primary/25 text-[var(--primary)]">
            {rightsLabel(level || "unknown")}
          </span>
          {channel ? <span className="chip" title="内容频道">{contentChannelLabel(channel)}</span> : null}
          {optionalText(post.language) ? <span className="chip">{toText(post.language)}</span> : null}
          {status && status !== "active" ? (
            <StatusBadge kind="generic" value={status} label={status === "retracted" ? "已撤稿" : status} tone={status === "retracted" ? "danger" : "neutral"} />
          ) : null}
          {post.isHistorical || post.is_historical ? <span className="chip">历史资料</span> : null}
        </div>
        {url ? (
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            className={cn(
              "rounded-sm focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-ring",
              CARD_TARGET_CLASS,
            )}
          >
            {titleNode}
          </a>
        ) : (
          titleNode
        )}
      </CardHeader>
      <CardContent className="space-y-3 px-4">
        {linkOnly ? (
          <p className="rounded-lg border border-dashed border-border bg-background/60 px-3 py-2 text-xs leading-5 text-muted-foreground">
            该来源仅许可原文链接，不展示正文片段。
          </p>
        ) : excerpt ? (
          <p className="line-clamp-4 text-sm leading-6 text-muted-foreground">{excerpt}</p>
        ) : (
          <p className="text-xs leading-5 text-muted-foreground">暂无获准展示的摘要。</p>
        )}

        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-muted-foreground">
          <span className="font-medium text-foreground/80">{sourceName}</span>
          {publishedAt ? (
            <time dateTime={String(publishedAt)} title={fmtDateTime(publishedAt)}>
              发布 {fmtRelative(publishedAt)}
            </time>
          ) : null}
          {observedAt ? (
            <span title={fmtDateTime(observedAt)}>抓取 {fmtDateTime(observedAt)}</span>
          ) : null}
          {optionalNumber(post.rev ?? post.currentRev ?? post.current_rev) !== null ? (
            <span className="num">v{toText(post.rev ?? post.currentRev ?? post.current_rev)}</span>
          ) : null}
        </div>

        <div className="relative z-10 flex flex-wrap items-center gap-3 text-xs">
          {url ? (
            <a
              href={url}
              target="_blank"
              rel="noopener noreferrer"
              className="link inline-flex items-center gap-1"
            >
              查看原文
              <ExternalLink className="size-3" aria-hidden="true" />
            </a>
          ) : (
            <span className="text-muted-foreground">未提供原文链接</span>
          )}
          {eventId ? (
            <Link href={`/events/${encodeURIComponent(eventId)}`} className="link">
              关联事件
            </Link>
          ) : null}
          {optionalText(post.originFamily ?? post.origin_family) ? (
            <span className="text-muted-foreground">
              来源族：{toText(post.originFamily ?? post.origin_family)}
            </span>
          ) : null}
        </div>
      </CardContent>
    </Card>
  );
}

function normalizedPosts(payload: unknown): AnyRecord[] {
  return listOf(payload);
}

export default function FeedPage() {
  const { scopeId, scopes, setScopeId } = useSession();
  const [tab, setTab] = useState<FeedTab>("posts");
  const [sort, setSort] = useState("latest");
  const [followed, setFollowed] = useState("all");
  const [viewFilter, setViewFilter] = useState("all");
  const [verification, setVerification] = useState("all");
  const [channel, setChannel] = useState("all");
  const [range, setRange] = useState("all");
  const [minScore, setMinScore] = useState("all");
  const [ready, setReady] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);

  const [eventsState, setEventsState] = useState<FeedListState<EventItem>>({
    key: "",
    items: [],
    total: 0,
    nextCursor: null,
  });
  const [postsState, setPostsState] = useState<FeedListState<AnyRecord>>({
    key: "",
    items: [],
    total: 0,
    nextCursor: null,
  });
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [moreError, setMoreError] = useState<ApiError | null>(null);
  const [pendingNew, setPendingNew] = useState<EventItem[] | null>(null);
  const [checking, setChecking] = useState(false);

  const initializedRef = useRef(false);
  const restoreScrollRef = useRef<number | null>(null);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (initializedRef.current) return;
    initializedRef.current = true;
    try {
      const raw = window.sessionStorage.getItem("fsr-feed-scroll");
      if (raw) {
        const saved = JSON.parse(raw) as { y?: number; ts?: number };
        if (typeof saved.y === "number" && (!saved.ts || Date.now() - saved.ts < 5 * 60 * 1000)) {
          restoreScrollRef.current = saved.y;
        }
        window.sessionStorage.removeItem("fsr-feed-scroll");
      }
    } catch {
      // Session storage is optional.
    }

    const params = new URLSearchParams(window.location.search);
    if (params.get("tab") === "events") setTab("events");
    const querySort = params.get("sort");
    if (querySort === "score") setSort("score");
    if (params.get("followed") === "true") setFollowed("followed");
    if (params.get("view") === "team") setViewFilter("team");
    if (params.get("sort") === "latest" && querySort !== "score") setSort("latest");
    const queryRange = params.get("range");
    if (queryRange && RANGE_OPTIONS.some((option) => option.value === queryRange)) setRange(queryRange);
    const queryVerification = params.get("verification");
    if (queryVerification && VERIFICATION_OPTIONS.some((option) => option.value === queryVerification)) {
      setVerification(queryVerification);
    }
    const queryMinScore = params.get("minScore");
    if (queryMinScore && SCORE_OPTIONS.some((option) => option.value === queryMinScore)) {
      setMinScore(queryMinScore);
    }
    const queryChannel = params.get("channel");
    if (queryChannel && CHANNEL_FILTER_OPTIONS.some((option) => option.value === queryChannel)) {
      setChannel(queryChannel);
    }
    const queryScope = params.get("scopeId");
    if (queryScope && scopes.some((scope) => scope.id === queryScope)) setScopeId(queryScope);
    setReady(true);
  }, [scopes, setScopeId]);

  const requestParams = useMemo(() => {
    const params: Record<string, string | number | boolean | undefined> = { limit: 30 };
    if (scopeId) params.scopeId = scopeId;
    if (channel !== "all") params.channel = channel;
    if (tab === "events") {
      params.sort = sort;
      if (followed === "followed") params.followed = true;
      if (viewFilter === "team") params.view = "team";
      if (verification !== "all") params.verification = verification;
      if (minScore !== "all") params.minScore = minScore;
      if (range !== "all") {
        const days = range === "24h" ? 1 : range === "7d" ? 7 : 30;
        params.after = new Date(Date.now() - days * 86400000).toISOString();
      }
    }
    return params;
  }, [channel, followed, minScore, range, scopeId, sort, tab, verification, viewFilter]);

  const requestKey = useMemo(() => JSON.stringify(requestParams), [requestParams]);

  useEffect(() => {
    if (!ready) return;
    let alive = true;
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    setMoreError(null);
    setPendingNew(null);
    if (tab === "events") {
      setEventsState({ key: requestKey, items: [], total: 0, nextCursor: null });
    } else {
      setPostsState({ key: requestKey, items: [], total: 0, nextCursor: null });
    }

    const endpoint = tab === "events" ? "/events" : "/posts";
    get<unknown>(withQuery(endpoint, requestParams), { signal: controller.signal })
      .then((response) => {
        if (!alive) return;
        if (tab === "events") {
          setEventsState({
            key: requestKey,
            items: normalizeEvents(response.data),
            total: listTotal(response.data, response.meta),
            nextCursor: nextCursorOf(response.data, response.meta),
          });
        } else {
          setPostsState({
            key: requestKey,
            items: normalizedPosts(response.data),
            total: listTotal(response.data, response.meta),
            nextCursor: nextCursorOf(response.data, response.meta),
          });
        }
      })
      .catch((err: unknown) => {
        if (!alive || isAbortError(err)) return;
        setError(toApiError(err));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });

    return () => {
      alive = false;
      controller.abort();
    };
  }, [ready, tab, requestKey, requestParams, reloadTick]);

  const activeEvents = eventsState.key === requestKey ? eventsState : null;
  const activePosts = postsState.key === requestKey ? postsState : null;
  const isLoading = !ready || loading || (tab === "events" ? !activeEvents : !activePosts);
  const items = tab === "events" ? activeEvents?.items ?? [] : activePosts?.items ?? [];
  const total = tab === "events" ? activeEvents?.total ?? 0 : activePosts?.total ?? 0;
  const nextCursor = tab === "events" ? activeEvents?.nextCursor ?? null : activePosts?.nextCursor ?? null;

  useEffect(() => {
    if (isLoading || restoreScrollRef.current === null) return;
    const target = restoreScrollRef.current;
    restoreScrollRef.current = null;
    window.requestAnimationFrame(() => window.scrollTo({ top: target, behavior: "auto" }));
  }, [isLoading, tab]);

  useEffect(() => {
    if (!ready || tab !== "posts") return;
    let cancelled = false;
    const pullLatest = async () => {
      if (document.hidden) return;
      try {
        const response = await get<unknown>(withQuery("/posts", requestParams));
        if (cancelled) return;
        const fresh = normalizedPosts(response.data);
        setPostsState((current) => {
          if (current.key !== requestKey) return current;
          const known = new Set(current.items.map((item) => toText(item.id)));
          const added = fresh.filter((item) => !known.has(toText(item.id)));
          const nextTotal = Math.max(current.total, listTotal(response.data, response.meta));
          if (added.length === 0) {
            return current.total === nextTotal ? current : { ...current, total: nextTotal };
          }
          return {
            ...current,
            items: [...added, ...current.items],
            total: nextTotal,
            nextCursor: current.nextCursor ?? nextCursorOf(response.data, response.meta),
          };
        });
      } catch {
        // Keep the readable list on transient background refresh failures.
      }
    };
    const timer = window.setInterval(() => void pullLatest(), 15000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [ready, tab, requestKey, requestParams]);

  const saveScrollPosition = () => {
    try {
      window.sessionStorage.setItem(
        "fsr-feed-scroll",
        JSON.stringify({ y: window.scrollY, ts: Date.now() }),
      );
    } catch {
      // Ignore storage limitations.
    }
  };

  const resetFilters = () => {
    setSort("latest");
    setFollowed("all");
    setViewFilter("all");
    setVerification("all");
    setChannel("all");
    setRange("all");
    setMinScore("all");
    setPendingNew(null);
  };

  const filtersActive =
    channel !== "all" ||
    (tab === "events" &&
      (sort !== "latest" ||
        followed !== "all" ||
        viewFilter !== "all" ||
        verification !== "all" ||
        range !== "all" ||
        minScore !== "all"));

  const loadMore = async () => {
    if (!nextCursor || loadingMore) return;
    setLoadingMore(true);
    setMoreError(null);
    const endpoint = tab === "events" ? "/events" : "/posts";
    const keyAtRequest = requestKey;
    try {
      const response = await get<unknown>(
        withQuery(endpoint, { ...requestParams, cursor: nextCursor }),
      );
      if (tab === "events") {
        const nextItems = normalizeEvents(response.data);
        setEventsState((current) => {
          if (current.key !== keyAtRequest) return current;
          const known = new Set(current.items.map((item) => item.id));
          return {
            ...current,
            items: [...current.items, ...nextItems.filter((item) => !known.has(item.id))],
            total: Math.max(current.total, listTotal(response.data, response.meta)),
            nextCursor: nextCursorOf(response.data, response.meta),
          };
        });
      } else {
        const nextItems = normalizedPosts(response.data);
        setPostsState((current) => {
          if (current.key !== keyAtRequest) return current;
          const known = new Set(current.items.map((item) => toText(item.id)));
          return {
            ...current,
            items: [
              ...current.items,
              ...nextItems.filter((item) => !known.has(toText(item.id))),
            ],
            total: Math.max(current.total, listTotal(response.data, response.meta)),
            nextCursor: nextCursorOf(response.data, response.meta),
          };
        });
      }
    } catch (err) {
      setMoreError(toApiError(err));
    } finally {
      setLoadingMore(false);
    }
  };

  const checkForUpdates = async () => {
    if (checking || isLoading || tab !== "events") return;
    setChecking(true);
    try {
      const response = await get<unknown>(withQuery("/events", requestParams));
      const fresh = normalizeEvents(response.data);
      const known = new Set((activeEvents?.items ?? []).map((item) => item.id));
      const added = fresh.filter((item) => !known.has(item.id));
      if (added.length === 0) {
        toast.info("暂无新动态");
      } else {
        setPendingNew(fresh);
        toast.info(`发现 ${added.length} 条新动态`);
      }
    } catch (err) {
      toast.error(toApiError(err).message || "检查更新失败");
    } finally {
      setChecking(false);
    }
  };

  const applyPending = () => {
    if (!pendingNew || !activeEvents) return;
    const keyAtRequest = requestKey;
    const fresh = pendingNew;
    setEventsState((current) => {
      if (current.key !== keyAtRequest) return current;
      const knownFresh = new Set(fresh.map((item) => item.id));
      return {
        ...current,
        items: [...fresh, ...current.items.filter((item) => !knownFresh.has(item.id))],
      };
    });
    setPendingNew(null);
    toast.success("已显示新动态");
  };

  const pendingCount = pendingNew
    ? pendingNew.filter((item) => !(activeEvents?.items ?? []).some((existing) => existing.id === item.id)).length
    : 0;

  return (
    <PageStack>
      <PageHeader
        eyebrow="信息聚合"
        title="全部消息"
        actions={
          <Button
            variant="secondary"
            size="sm"
            className="h-9"
            onClick={() => {
              if (tab === "events") void checkForUpdates();
              else setReloadTick((value) => value + 1);
            }}
            disabled={checking || isLoading}
          >
            <RefreshCw className={cn("size-3.5", (checking || isLoading) && "animate-spin")} aria-hidden="true" />
            {tab === "events" ? (checking ? "正在检查…" : "检查更新") : isLoading ? "刷新中…" : "刷新"}
          </Button>
        }
      />

      <Toolbar className="gap-2">
        <Tabs
          value={tab}
          onValueChange={(value) => {
            setTab(value as FeedTab);
            setPendingNew(null);
          }}
          variant="pill"
        >
          <TabsList className="bg-muted/70">
            <TabsTrigger value="posts" icon={<FileText className="size-3.5" aria-hidden="true" />}>
              全部消息
            </TabsTrigger>
            <TabsTrigger value="events" icon={<Newspaper className="size-3.5" aria-hidden="true" />}>
              事件
            </TabsTrigger>
          </TabsList>
        </Tabs>

        <div className="ml-auto flex flex-wrap items-center gap-2">
          <div className="w-[150px]">
            <FieldSelect
              value={channel}
              onValueChange={setChannel}
              options={CHANNEL_FILTER_OPTIONS}
              ariaLabel="内容频道"
              className="[&_button]:h-8 [&_button]:rounded-full [&_button]:px-3 [&_button]:text-xs"
            />
          </div>
          {tab === "events" ? (
            <>
              <div className="w-[116px]">
                <FieldSelect
                  value={sort}
                  onValueChange={setSort}
                  options={SORT_OPTIONS}
                  ariaLabel="排序"
                  className="[&_button]:h-8 [&_button]:rounded-full [&_button]:px-3 [&_button]:text-xs"
                />
              </div>
              <div className="w-[108px]">
                <FieldSelect
                  value={followed}
                  onValueChange={setFollowed}
                  options={FOLLOW_OPTIONS}
                  ariaLabel="关注筛选"
                  className="[&_button]:h-8 [&_button]:rounded-full [&_button]:px-3 [&_button]:text-xs"
                />
              </div>
              <div className="w-[124px]">
                <FieldSelect
                  value={viewFilter}
                  onValueChange={setViewFilter}
                  options={VIEW_OPTIONS}
                  ariaLabel="视图"
                  className="[&_button]:h-8 [&_button]:rounded-full [&_button]:px-3 [&_button]:text-xs"
                />
              </div>
              <div className="w-[118px]">
                <FieldSelect
                  value={verification}
                  onValueChange={setVerification}
                  options={VERIFICATION_OPTIONS}
                  ariaLabel="核验状态"
                  className="[&_button]:h-8 [&_button]:rounded-full [&_button]:px-3 [&_button]:text-xs"
                />
              </div>
              <div className="w-[132px]">
                <FieldSelect
                  value={range}
                  onValueChange={setRange}
                  options={RANGE_OPTIONS}
                  ariaLabel="时间范围"
                  className="[&_button]:h-8 [&_button]:rounded-full [&_button]:px-3 [&_button]:text-xs"
                />
              </div>
              <div className="w-[124px]">
                <FieldSelect
                  value={minScore}
                  onValueChange={setMinScore}
                  options={SCORE_OPTIONS}
                  ariaLabel="重要性"
                  className="[&_button]:h-8 [&_button]:rounded-full [&_button]:px-3 [&_button]:text-xs"
                />
              </div>
            </>
          ) : null}
          {filtersActive ? (
            <Button variant="ghost" size="sm" onClick={resetFilters} className="h-8">
              <FilterX className="size-3.5" aria-hidden="true" />
              清除筛选
            </Button>
          ) : null}
        </div>
      </Toolbar>

      {pendingNew && pendingCount > 0 ? (
        <div className="sticky top-[72px] z-20 flex justify-center">
          <button
            type="button"
            onClick={applyPending}
            className="inline-flex items-center gap-2 rounded-full border border-[color-mix(in_oklab,var(--primary)_35%,var(--border))] bg-card px-4 py-2 text-sm font-medium text-[var(--primary)] shadow-md transition-colors hover:bg-primary/5"
          >
            <BellRing className="size-4" aria-hidden="true" />
            查看 {pendingCount} 条更新
          </button>
        </div>
      ) : null}

      {isLoading ? (
        <div className="space-y-3">
          <LoadingState label="正在加载消息…" rows={4} />
        </div>
      ) : error ? (
        <ErrorState
          error={error}
          title={tab === "posts" ? "消息暂时无法加载" : "事件暂时无法加载"}
          onRetry={() => setReloadTick((value) => value + 1)}
        />
      ) : items.length === 0 ? (
        <EmptyState
          icon={tab === "events" ? Newspaper : FileText}
          title={tab === "events" ? "当前条件没有匹配的事件" : "还没有收到消息"}
          action={
            filtersActive ? (
              <Button variant="secondary" size="sm" onClick={resetFilters}>
                <RotateCcw className="size-3.5" aria-hidden="true" />
                清除筛选
              </Button>
            ) : (
              <Link href="/watch" className="link text-sm">
                设置关注
              </Link>
            )
          }
        />
      ) : (
        <>
          <div
            ref={containerRef}
            className="space-y-2.5"
            onClickCapture={(event) => {
              const target = event.target as HTMLElement | null;
              if (target?.closest('a[href^="/events/"]')) saveScrollPosition();
            }}
          >
            {tab === "events"
              ? (items as EventItem[]).map((event) => <EventCard key={event.id} event={event} />)
              : (items as AnyRecord[]).map((post, index) => (
                  <PostCard key={toText(post.id, String(index))} post={post} />
                ))}
          </div>

          {moreError ? (
            <InlineAlert
              variant="danger"
              title="加载更多失败"
              action={
                <Button variant="secondary" size="sm" onClick={() => void loadMore()}>
                  重试
                </Button>
              }
            >
              {moreError.message}
            </InlineAlert>
          ) : null}

          <div className="flex flex-col items-center gap-2 py-2">
            <p className="num text-xs text-muted-foreground">
              已加载 {items.length} 条{total > 0 ? ` · 共 ${fmtNumber(total)} 条` : ""}
            </p>
            {nextCursor ? (
              <Button variant="secondary" onClick={() => void loadMore()} disabled={loadingMore}>
                {loadingMore ? "正在加载…" : "加载更多"}
              </Button>
            ) : items.length >= 30 ? (
              <p className="text-xs text-muted-foreground">已显示全部可加载内容</p>
            ) : null}
          </div>
        </>
      )}
    </PageStack>
  );
}
