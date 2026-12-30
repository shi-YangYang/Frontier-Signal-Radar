"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  ArrowUpRight,
  Bell,
  Building2,
  Clock3,
  Flame,
  Newspaper,
  RefreshCw,
  Sparkles,
  SquareCheckBig,
  TrendingUp,
} from "lucide-react";
import { useSession } from "@/components/providers";
import {
  Card,
  CardAction,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, LoadingState, StatusBadge, VerificationBadge } from "@/components/ui/feedback";
import { EventCard } from "@/components/ui/event-card";
import { FieldSelect } from "@/components/ui/form";
import { PageHeader, PageStack, PageWithAside, SectionHeading } from "@/components/ui/page";
import { get, isAbortError, toApiError, withQuery, type ApiError, type ApiMeta } from "@/lib/api";
import { fmtDateLong, fmtDateTime, fmtNumber, fmtRelative, fmtScore, localTimeZone } from "@/lib/format";
import { statusLabel } from "@/lib/labels";
import {
  asEvent,
  eventCreatedOrPublished,
  eventScore,
  eventTitle,
  isRecord,
  listOf,
  listTotal,
  normalizeEvents,
  optionalNumber,
  optionalText,
  toRecord,
  toText,
  type AnyRecord,
  type EventItem,
} from "@/lib/normalize";
import {
  trendChangeText,
  trendCoverage,
  trendCurrent,
  trendId,
  trendName,
  trendRows,
  trendStatus,
} from "@/lib/trends";
import { cn } from "@/lib/ui";

const VIEW_OPTIONS = [
  { value: "for-you", label: "与我相关" },
  { value: "latest", label: "最新" },
  { value: "followed", label: "关注" },
  { value: "team", label: "团队推荐" },
];

type BriefConclusion = { text: string; eventId?: string };

type HomeNumbers = {
  newEvents24h: number | null;
  highImpact: number | null;
  followedChanges: number | null;
  openTasks: number | null;
};

type HomeData = {
  brief: { title: string; text: string; conclusions: BriefConclusion[] } | null;
  top10: EventItem[];
  feed: EventItem[];
  numbers: HomeNumbers;
  date: string | null;
  timezone: string | null;
  updatedAt: string | null;
  degradedCount: number | null;
  degradedNames: string[];
  risingTopics: AnyRecord[];
  dueTasks: AnyRecord[];
  hotKeywords: string[];
  unreadCount: number | null;
  nextUpdateAt: string | null;
  fallback: boolean;
};

function eventItemsFrom(value: unknown): EventItem[] {
  const raw = Array.isArray(value)
    ? value
    : isRecord(value) && Array.isArray(value.items)
      ? value.items
      : isRecord(value) && Array.isArray(value.events)
        ? value.events
        : [];
  const out: EventItem[] = [];
  for (const entry of raw) {
    const record = toRecord(entry);
    const inner = isRecord(record.event) ? record.event : record;
    const event = asEvent(inner);
    if (!event) continue;
    out.push({
      ...event,
      reasons: record.reasons ?? inner.reasons ?? (record.reason ? [record.reason] : undefined),
      followed: record.followed ?? inner.followed,
      reduced: record.reduced ?? inner.reduced,
    });
  }
  return out;
}

function firstArray(root: AnyRecord, keys: string[]): unknown[] {
  for (const key of keys) {
    const value = root[key];
    if (Array.isArray(value)) return value;
    if (isRecord(value) && Array.isArray(value.items)) return value.items;
  }
  return [];
}

function parseBrief(value: unknown): HomeData["brief"] {
  if (typeof value === "string" && value.trim()) {
    return { title: "今日简报", text: value, conclusions: [] };
  }
  const brief = toRecord(value);
  const text = toText(brief.text ?? brief.summary ?? brief.content ?? brief.body).trim();
  const title = toText(brief.title).trim();
  if (!text && !title) return null;
  const conclusions: BriefConclusion[] = [];
  if (Array.isArray(brief.conclusions)) {
    for (const entry of brief.conclusions) {
      if (typeof entry === "string" && entry.trim()) {
        conclusions.push({ text: entry });
      } else if (isRecord(entry)) {
        const conclusionText = toText(entry.text ?? entry.statement ?? entry.summary ?? entry.label).trim();
        if (!conclusionText) continue;
        conclusions.push({
          text: conclusionText,
          eventId: optionalText(entry.eventId ?? entry.event_id ?? entry.targetId),
        });
      }
    }
  }
  return { title: title || "今日简报", text: text || "今日简报已更新。", conclusions };
}

function parseHome(payload: unknown, meta: ApiMeta): HomeData | null {
  const root = toRecord(payload);
  const home = isRecord(root.home) ? { ...root, ...root.home } : root;
  const hasHomeShape = ["brief", "top10", "top_events", "topEvents", "numbers", "feed", "events"].some(
    (key) => key in home,
  );
  if (!hasHomeShape) return null;

  const top10 = eventItemsFrom(home.top10 ?? home.top_events ?? home.topEvents ?? home.ten);
  const feed = eventItemsFrom(home.feed ?? home.timeline ?? home.live ?? home.latestEvents ?? home.events);
  const numbersRaw = toRecord(home.numbers ?? home.stats ?? home.counts);
  const numbers: HomeNumbers = {
    newEvents24h: optionalNumber(numbersRaw.newEvents24h ?? numbersRaw.new_events_24h ?? numbersRaw.newEvents),
    highImpact: optionalNumber(numbersRaw.highImpact ?? numbersRaw.high_impact ?? numbersRaw.highScore),
    followedChanges: optionalNumber(
      numbersRaw.followedChanges ?? numbersRaw.followed_changes ?? numbersRaw.watchedChanges,
    ),
    openTasks: optionalNumber(numbersRaw.openTasks ?? numbersRaw.open_tasks ?? numbersRaw.pendingTasks),
  };

  const degradedRaw = home.degradedSources ?? home.degraded_sources ?? home.delayedSources ?? home.delayed_sources;
  let degradedCount: number | null = null;
  let degradedNames: string[] = [];
  if (Array.isArray(degradedRaw)) {
    degradedCount = degradedRaw.length;
    degradedNames = degradedRaw
      .map((entry) => (isRecord(entry) ? toText(entry.name ?? entry.label ?? entry.source) : toText(entry)))
      .filter(Boolean);
  } else if (isRecord(degradedRaw)) {
    degradedCount = optionalNumber(degradedRaw.count ?? degradedRaw.total);
    degradedNames = Array.isArray(degradedRaw.items)
      ? degradedRaw.items.map((entry) => toText(isRecord(entry) ? entry.name : entry)).filter(Boolean)
      : [];
  } else {
    degradedCount = optionalNumber(degradedRaw);
  }

  const keywordRaw = firstArray(home, ["hotKeywords", "hot_keywords", "keywords", "hotTerms", "hot_terms"]);
  const hotKeywords = keywordRaw
    .map((entry) => (isRecord(entry) ? toText(entry.keyword ?? entry.term ?? entry.label ?? entry.text) : toText(entry)))
    .filter(Boolean);

  const unreadRaw = home.unreadInbox ?? home.unread_inbox ?? home.inbox;
  const unreadCount =
    optionalNumber(isRecord(unreadRaw) ? unreadRaw.unreadCount ?? unreadRaw.unread_count : unreadRaw) ??
    (Array.isArray(unreadRaw) ? unreadRaw.length : null);

  return {
    brief: parseBrief(home.brief),
    top10,
    feed: feed.length ? feed : top10,
    numbers,
    date: optionalText(home.date ?? home.today) ?? optionalText(meta.asOf) ?? null,
    timezone: optionalText(home.timezone ?? home.tz) ?? null,
    updatedAt: optionalText(home.updatedAt ?? home.updated_at) ?? optionalText(meta.asOf) ?? null,
    degradedCount,
    degradedNames,
    risingTopics: firstArray(home, ["risingTopics", "rising_topics", "risingThemes", "trends"]).map(toRecord),
    dueTasks: firstArray(home, ["dueTasks", "due_tasks", "tasks"]).map(toRecord),
    hotKeywords,
    unreadCount,
    nextUpdateAt: optionalText(home.nextUpdateAt ?? home.next_update_at ?? home.nextPollAt) ?? null,
    fallback: false,
  };
}

async function fetchFallbackHome(
  scopeId: string,
  view: string,
  signal: AbortSignal,
): Promise<HomeData> {
  const scopeParam = scopeId ? { scopeId } : {};
  const eventParams: Record<string, string | number | boolean | undefined> = {
    ...scopeParam,
    limit: 20,
  };
  if (view === "latest") eventParams.sort = "latest";
  if (view === "team") eventParams.view = "team";
  if (view === "followed") {
    eventParams.view = "followed";
    eventParams.followed = true;
  }

  const [eventsResult, trendsResult, tasksResult, inboxResult] = await Promise.allSettled([
    get<unknown>(withQuery("/events", eventParams), { signal }),
    get<unknown>(withQuery("/trends", { ...scopeParam, window: 7 }), { signal }),
    get<unknown>(withQuery("/tasks", { ...scopeParam, view: "mine", status: "open", limit: 5 }), { signal }),
    get<unknown>(withQuery("/inbox", { ...scopeParam, unread: "true", limit: 5 }), { signal }),
  ]);

  if (eventsResult.status === "rejected") throw eventsResult.reason;
  let events = eventItemsFrom(eventsResult.value.data);
  if (events.length === 0) events = normalizeEvents(eventsResult.value.data);

  const tasks = tasksResult.status === "fulfilled" ? listOf(tasksResult.value.data) : [];
  const openTasks =
    tasksResult.status === "fulfilled"
      ? listTotal(tasksResult.value.data, tasksResult.value.meta)
      : null;
  const trends = trendsResult.status === "fulfilled" ? trendRows(trendsResult.value.data) : [];
  const inboxItems = inboxResult.status === "fulfilled" ? listOf(inboxResult.value.data) : [];
  const unreadCount =
    inboxResult.status === "fulfilled"
      ? optionalNumber(toRecord(inboxResult.value.data).unreadCount ?? inboxResult.value.meta.unreadCount) ??
        listTotal(inboxResult.value.data, inboxResult.value.meta)
      : null;

  return {
    brief: null,
    top10: [],
    feed: events,
    numbers: {
      newEvents24h: null,
      highImpact: null,
      followedChanges: null,
      openTasks,
    },
    date: null,
    timezone: localTimeZone(),
    updatedAt: eventsResult.value.meta.asOf ?? null,
    degradedCount: null,
    degradedNames: [],
    risingTopics: trends.slice(0, 4),
    dueTasks: tasks.slice(0, 5),
    hotKeywords: [],
    unreadCount,
    nextUpdateAt: null,
    fallback: true,
  };
}

function MetricTile({
  label,
  value,
  hint,
  href,
  icon: Icon,
}: {
  label: string;
  value: number | null;
  hint: string;
  href: string;
  icon: typeof Newspaper;
}) {
  return (
    <Link href={href} className="metric-tile group">
      <span className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
        <span>{label}</span>
        <Icon className="size-4 opacity-70 transition-opacity group-hover:opacity-100" aria-hidden="true" />
      </span>
      <span className="num text-[28px] font-semibold leading-9 tracking-[-0.02em] text-foreground">
        {value === null ? "—" : fmtNumber(value)}
      </span>
      <span className="text-[11px] leading-4 text-muted-foreground">{hint}</span>
    </Link>
  );
}

function AsidePanel({
  title,
  icon: Icon,
  children,
  action,
}: {
  title: string;
  icon: typeof TrendingUp;
  children: React.ReactNode;
  action?: React.ReactNode;
}) {
  return (
    <Card size="compact" className="gap-3">
      <CardHeader className="flex-row items-center justify-between gap-2 px-4">
        <div className="flex items-center gap-2">
          <Icon className="size-4 text-[var(--primary)]" aria-hidden="true" />
          <CardTitle as="h2" className="text-sm font-semibold">
            {title}
          </CardTitle>
        </div>
        <CardAction className="static justify-self-auto">{action}</CardAction>
      </CardHeader>
      <CardContent className="px-4">{children}</CardContent>
    </Card>
  );
}

export default function TodayPage() {
  const { scopeId, scopes, user, refresh: refreshSession } = useSession();
  const [view, setView] = useState("for-you");
  const [tick, setTick] = useState(0);
  const requestKey = `${scopeId}|${view}`;
  const [state, setState] = useState<{
    key: string;
    data: HomeData | null;
    error: ApiError | null;
    loading: boolean;
  }>({ key: "", data: null, error: null, loading: true });

  useEffect(() => {
    let alive = true;
    const controller = new AbortController();
    setState((current) => ({ key: requestKey, data: null, error: null, loading: true }));

    const run = async () => {
      try {
        let parsed: HomeData | null = null;
        try {
          const response = await get<unknown>(
            withQuery("/home", { scopeId: scopeId || undefined, view: view === "for-you" ? "mine" : view }),
            { signal: controller.signal },
          );
          parsed = parseHome(response.data, response.meta);
        } catch (error) {
          if (isAbortError(error)) return;
          const apiError = toApiError(error);
          if (![404, 405, 501].includes(apiError.status)) throw apiError;
        }
        if (!parsed) {
          parsed = await fetchFallbackHome(scopeId, view, controller.signal);
        } else if (!parsed.fallback) {
          const scopeParam = scopeId ? { scopeId } : {};
          const feedParams: Record<string, string | number | boolean | undefined> = { ...scopeParam, limit: 8 };
          if (view === "latest") feedParams.sort = "latest";
          if (view === "team") feedParams.view = "team";
          if (view === "followed") {
            feedParams.view = "followed";
            feedParams.followed = true;
          }
          const [trendsResult, tasksResult, inboxResult, feedResult] = await Promise.allSettled([
            parsed.risingTopics.length === 0
              ? get<unknown>(withQuery("/trends", { ...scopeParam, window: 7 }), { signal: controller.signal })
              : Promise.resolve(null),
            parsed.dueTasks.length === 0
              ? get<unknown>(withQuery("/tasks", { ...scopeParam, view: "mine", status: "open", limit: 5 }), { signal: controller.signal })
              : Promise.resolve(null),
            parsed.unreadCount === null
              ? get<unknown>(withQuery("/inbox", { ...scopeParam, unread: "true", limit: 5 }), { signal: controller.signal })
              : Promise.resolve(null),
            parsed.feed.length === 0
              ? get<unknown>(withQuery("/events", feedParams), { signal: controller.signal })
              : Promise.resolve(null),
          ]);
          if (trendsResult.status === "fulfilled" && trendsResult.value) {
            parsed.risingTopics = trendRows(trendsResult.value.data).slice(0, 4);
          }
          if (tasksResult.status === "fulfilled" && tasksResult.value) {
            parsed.dueTasks = listOf(tasksResult.value.data).slice(0, 5);
          }
          if (inboxResult.status === "fulfilled" && inboxResult.value) {
            const inboxRoot = toRecord(inboxResult.value.data);
            parsed.unreadCount =
              optionalNumber(inboxRoot.unreadCount ?? inboxRoot.unread_count) ??
              listTotal(inboxResult.value.data, inboxResult.value.meta);
          }
          if (feedResult.status === "fulfilled" && feedResult.value) {
            const feedItems = eventItemsFrom(feedResult.value.data);
            parsed.feed = feedItems.length ? feedItems : normalizeEvents(feedResult.value.data);
          }
        }
        if (alive) setState({ key: requestKey, data: parsed, error: null, loading: false });
      } catch (error) {
        if (!alive || isAbortError(error)) return;
        setState({ key: requestKey, data: null, error: toApiError(error), loading: false });
      }
    };
    void run();
    return () => {
      alive = false;
      controller.abort();
    };
  }, [requestKey, scopeId, view, tick]);

  const active =
    state.key === requestKey
      ? state
      : { key: requestKey, data: null as HomeData | null, error: null as ApiError | null, loading: true };

  const data = active.data;
  const activeScope = scopes.find((scope) => scope.id === scopeId) ?? scopes[0];
  const viewLabel = VIEW_OPTIONS.find((option) => option.value === view)?.label ?? "与我相关";

  const verifiedFeed = useMemo(
    () => (data?.feed ?? []).filter((event) => event.verification === "verified"),
    [data],
  );
  const highPriority = useMemo(() => {
    const list = [...(data?.top10 ?? [])];
    return list.sort((a, b) => (eventScore(b) ?? -1) - (eventScore(a) ?? -1)).slice(0, 10);
  }, [data]);

  const scopeQuery = scopeId ? `scopeId=${encodeURIComponent(scopeId)}` : "";
  const feedLink = (extra: Record<string, string>) => {
    const params = new URLSearchParams(extra);
    if (scopeId) params.set("scopeId", scopeId);
    return `/feed?${params.toString()}`;
  };

  const lastUpdated = data?.updatedAt ?? null;
  const dateText = data?.date ? fmtDateLong(data.date) : fmtDateLong(new Date());
  const timezone = data?.timezone || localTimeZone();
  const brief = data?.brief ?? null;
  const topEvents = highPriority;
  const liveEvents = (data?.feed ?? []).slice(0, 6);

  const refreshAll = () => {
    void refreshSession();
    setTick((value) => value + 1);
  };

  return (
    <PageWithAside
      asideTitle="今日辅助信息"
      aside={
        <>
          <AsidePanel title="7 日上升主题" icon={TrendingUp} action={<Link href="/trends" className="link text-xs">全部</Link>}>
            {data && data.risingTopics.length > 0 ? (
              <ul className="space-y-3">
                {data.risingTopics.slice(0, 4).map((row, index) => {
                  const id = trendId(row, index);
                  const change = trendChangeText(row);
                  const current = trendCurrent(row);
                  const coverage = trendCoverage(row);
                  return (
                    <li key={`${id}-${index}`}>
                      <Link
                        href={`/trends?theme=${encodeURIComponent(trendName(row))}`}
                        className="group flex items-start justify-between gap-2 rounded-lg py-0.5"
                      >
                        <div className="min-w-0">
                          <p className="truncate text-sm font-medium text-foreground group-hover:text-[var(--primary)]">
                            {trendName(row)}
                          </p>
                          <p className="num mt-0.5 text-xs text-muted-foreground">
                            {current === null ? "当期 —" : `当期 ${fmtNumber(current)} 条`}
                            {trendStatus(row) === "coverage_gap"
                              ? ` · 覆盖率 ${coverage === null ? "—" : `${Math.round(coverage * 100)}%`}`
                              : ""}
                          </p>
                        </div>
                        <span
                          className={cn(
                            "num shrink-0 text-xs font-semibold",
                            change.tone === "up"
                              ? "text-[var(--success)]"
                              : change.tone === "down"
                                ? "text-destructive"
                                : "text-muted-foreground",
                          )}
                        >
                          {change.text}
                        </span>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="text-sm leading-6 text-muted-foreground">暂无足够的趋势数据。</p>
            )}
          </AsidePanel>

          <AsidePanel title="到期任务" icon={SquareCheckBig} action={<Link href="/tasks" className="link text-xs">任务</Link>}>
            {data && data.dueTasks.length > 0 ? (
              <ul className="space-y-2.5">
                {data.dueTasks.slice(0, 5).map((task, index) => (
                  <li key={toText(task.id, String(index))} className="rounded-lg border border-border/70 bg-background/60 px-3 py-2.5">
                    <Link href="/tasks" className="line-clamp-2 text-sm font-medium text-foreground hover:text-[var(--primary)]">
                      {toText(task.title ?? task.name, "未命名任务")}
                    </Link>
                    <div className="mt-1.5 flex flex-wrap items-center gap-2">
                      <StatusBadge kind="task" value={task.status} />
                      <span className="text-xs text-muted-foreground">
                        {task.dueAt || task.due_at ? `到期 ${fmtDateTime(task.dueAt ?? task.due_at)}` : "未设期限"}
                      </span>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="text-sm leading-6 text-muted-foreground">暂无到期的待办任务。</p>
            )}
          </AsidePanel>

          <AsidePanel title="热门关键词" icon={Sparkles}>
            {data && data.hotKeywords.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {data.hotKeywords.slice(0, 12).map((keyword) => (
                  <Link
                    key={keyword}
                    href={`/search?q=${encodeURIComponent(keyword)}`}
                    className="chip hover:border-border-strong hover:text-foreground"
                  >
                    {keyword}
                  </Link>
                ))}
              </div>
            ) : (
              <p className="text-sm leading-6 text-muted-foreground">暂无热门关键词。</p>
            )}
          </AsidePanel>

          {data?.unreadCount ? (
            <Link
              href="/inbox"
              className="flex items-center justify-between gap-3 rounded-2xl border border-border bg-card px-4 py-3.5 text-sm transition-colors hover:border-border-strong"
            >
              <span className="inline-flex items-center gap-2 font-medium text-foreground">
                <Bell className="size-4 text-[var(--primary)]" aria-hidden="true" />
                通知中心
              </span>
              <span className="num text-xs font-semibold text-[var(--primary)]">{data.unreadCount} 条未读</span>
            </Link>
          ) : null}
        </>
      }
    >
      <PageHeader
        eyebrow={
          <>
            <span className="size-1.5 rounded-full bg-[var(--primary)]" aria-hidden="true" />
            今日工作台
            {activeScope ? <span className="font-normal normal-case tracking-normal">· {activeScope.name}</span> : null}
          </>
        }
        title={dateText}
        description={
          user
            ? `${user.displayName}，先看今天的关键变化与证据。`
            : "先看今天的关键变化与证据。"
        }
        actions={
          <>
            <div className="w-[132px]">
              <FieldSelect
                value={view}
                onValueChange={setView}
                options={VIEW_OPTIONS}
                ariaLabel="动态视图"
                className="[&_button]:h-9 [&_button]:rounded-full [&_button]:bg-card [&_button]:text-xs"
              />
            </div>
            <Button variant="secondary" size="sm" onClick={refreshAll} className="h-9">
              <RefreshCw className="size-3.5" aria-hidden="true" />
              刷新
            </Button>
          </>
        }
        meta={
          <>
            <span className="inline-flex items-center gap-1.5">
              <Clock3 className="size-3.5" aria-hidden="true" />
              时区 {timezone}
            </span>
            <span>
              {lastUpdated ? `更新于 ${fmtRelative(lastUpdated)}` : "更新时间待获取"}
            </span>
            {data?.degradedCount !== null && data?.degradedCount !== undefined ? (
              <span className={data.degradedCount > 0 ? "text-[var(--warning)]" : undefined}>
                延迟源 {data.degradedCount}
                {data.degradedNames.length ? `（${data.degradedNames.slice(0, 2).join("、")}${data.degradedNames.length > 2 ? " 等" : ""}）` : ""}
              </span>
            ) : null}
          </>
        }
      />

      {active.loading ? (
        <PageStack>
          <LoadingState label="正在汇总今日信号…" rows={5} />
          <LoadingState label="正在读取动态与辅助信息…" rows={4} />
        </PageStack>
      ) : active.error ? (
        <ErrorState
          error={active.error}
          title="今日工作台暂时无法加载"
          onRetry={() => setTick((value) => value + 1)}
        />
      ) : data ? (
        <>
          <Card className="radar-canvas overflow-hidden border-border/80 py-0">
            <div className="relative p-5 sm:p-7">
              <div aria-hidden="true" className="pointer-events-none absolute -right-12 -top-24 hidden size-[330px] opacity-70 sm:block">
                <div className="radar-orbit absolute inset-0">
                  <div className="radar-sweep absolute inset-0 rounded-full bg-[conic-gradient(from_0deg,transparent_0deg,color-mix(in_oklab,var(--primary)_26%,transparent)_55deg,transparent_75deg)]" />
                  <span className="absolute right-[22%] top-[24%] size-2 rounded-full bg-[var(--primary)] shadow-[0_0_0_4px_color-mix(in_oklab,var(--primary)_16%,transparent)]" />
                </div>
              </div>

              <div className="relative max-w-[720px]">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="eyebrow text-[var(--primary)]">
                    <span className="size-1.5 rounded-full bg-[var(--primary)]" aria-hidden="true" />
                    今日概览
                  </span>
                  {data.fallback ? <span className="chip">实时汇总</span> : null}
                  {data.nextUpdateAt ? (
                    <span className="text-xs text-muted-foreground">
                      下次更新 {fmtRelative(data.nextUpdateAt)}
                    </span>
                  ) : null}
                </div>

                {brief ? (
                  <>
                    <h2 className="mt-3 text-[22px] font-semibold leading-8 tracking-[-0.02em] text-foreground sm:text-[26px] sm:leading-9">
                      {brief.title}
                    </h2>
                    <p className="mt-3 text-[15px] leading-7 text-muted-foreground">{brief.text}</p>
                    {brief.conclusions.length > 0 ? (
                      <ol className="mt-5 grid gap-2">
                        {brief.conclusions.map((conclusion, index) => (
                          <li key={`${conclusion.text}-${index}`} className="flex items-start gap-2.5 text-sm leading-6">
                            <span className="num mt-0.5 grid size-5 shrink-0 place-items-center rounded-full bg-primary/10 text-[11px] font-semibold text-[var(--primary)]">
                              {index + 1}
                            </span>
                            {conclusion.eventId ? (
                              <Link href={`/events/${encodeURIComponent(conclusion.eventId)}`} className="text-foreground hover:text-[var(--primary)]">
                                {conclusion.text}
                              </Link>
                            ) : (
                              <span className="text-foreground/85">{conclusion.text}</span>
                            )}
                          </li>
                        ))}
                      </ol>
                    ) : null}
                  </>
                ) : verifiedFeed.length > 0 ? (
                  <>
                    <h2 className="mt-3 text-[22px] font-semibold leading-8 tracking-[-0.02em] text-foreground sm:text-[26px] sm:leading-9">
                      今日简报待生成，先看已核实事件
                    </h2>
                    <p className="mt-2 text-sm leading-6 text-muted-foreground">
                      以下事件已完成证据核验，可先查看事实与来源。
                    </p>
                    <ol className="mt-4 grid gap-2">
                      {verifiedFeed.slice(0, 3).map((event, index) => (
                        <li key={event.id} className="flex items-start gap-2.5 text-sm leading-6">
                          <span className="num mt-0.5 grid size-5 shrink-0 place-items-center rounded-full bg-primary/10 text-[11px] font-semibold text-[var(--primary)]">
                            {index + 1}
                          </span>
                          <Link href={`/events/${encodeURIComponent(event.id)}`} className="text-foreground hover:text-[var(--primary)]">
                            {eventTitle(event)}
                          </Link>
                        </li>
                      ))}
                    </ol>
                  </>
                ) : (
                  <>
                    <h2 className="mt-3 text-[22px] font-semibold leading-8 tracking-[-0.02em] text-foreground sm:text-[26px] sm:leading-9">
                      正在收集首批资料
                    </h2>
                    <p className="mt-3 max-w-xl text-[15px] leading-7 text-muted-foreground">
                      首批来源正在采集与归并。完成采集后，这里会出现今日简报、已核实事件与相关依据。
                    </p>
                    {data.nextUpdateAt ? (
                      <p className="mt-2 text-xs text-muted-foreground">预计下次采集：{fmtDateTime(data.nextUpdateAt)}</p>
                    ) : null}
                    <div className="mt-5 flex flex-wrap gap-2">
                      <Link
                        href="/watch"
                        className="inline-flex h-9 items-center gap-1.5 rounded-full bg-primary px-4 text-sm font-medium text-primary-foreground hover:bg-primary/90"
                      >
                        设置关注
                        <ArrowUpRight className="size-3.5" aria-hidden="true" />
                      </Link>
                      <Link
                        href="/feed"
                        className="inline-flex h-9 items-center rounded-full border border-border bg-card px-4 text-sm font-medium text-foreground hover:border-border-strong"
                      >
                        查看动态
                      </Link>
                    </div>
                  </>
                )}
              </div>
            </div>
          </Card>

          <section aria-label="关键数字" className="grid grid-cols-2 gap-2.5 lg:grid-cols-4">
            <MetricTile
              label="24 小时新增事件"
              value={data.numbers.newEvents24h}
              hint="查看最新事件"
              href={feedLink({ range: "24h", sort: "latest", view: "latest" })}
              icon={Newspaper}
            />
            <MetricTile
              label="高重要性（I ≥ 75）"
              value={data.numbers.highImpact}
              hint="按重要性查看"
              href={feedLink({ minScore: "75", sort: "score", view: "latest" })}
              icon={Flame}
            />
            <MetricTile
              label="关注对象变化"
              value={data.numbers.followedChanges}
              hint="只看关注命中"
              href={feedLink({ followed: "true" })}
              icon={Building2}
            />
            <MetricTile
              label="待我处理的任务"
              value={data.numbers.openTasks}
              hint="进入我的任务"
              href={`/tasks?view=mine&status=open${scopeId ? `&scopeId=${encodeURIComponent(scopeId)}` : ""}`}
              icon={SquareCheckBig}
            />
          </section>

          <section aria-labelledby="today-top-heading" className="space-y-3">
            <SectionHeading
              id="today-top-heading"
              title={data.fallback ? "最新事件" : "今日十大"}
              meta={
                data.fallback
                  ? "按最新时间排列"
                  : topEvents.length > 0
                    ? `过去 24 小时高重要性事件 · 共 ${topEvents.length} 条`
                    : "过去 24 小时"
              }
              action={
                <Link href="/feed" className="link text-sm">
                  查看全部
                </Link>
              }
            />
            {topEvents.length > 0 ? (
              <div className="grid gap-3 lg:grid-cols-2">
                {topEvents.map((event, index) => (
                  <EventCard key={event.id} event={event} rank={data.fallback ? undefined : index + 1} />
                ))}
              </div>
            ) : (
              <EmptyState
                icon={Newspaper}
                title={data.fallback ? "当前视图暂无事件" : "今天还没有可展示的事件"}
                description="你可以切换范围或视图，也可以先设置关注对象。"
                action={
                  <Link href="/watch" className="link text-sm">
                    设置关注
                  </Link>
                }
              />
            )}
          </section>

          <section aria-labelledby="today-live-heading" className="space-y-3">
            <SectionHeading
              id="today-live-heading"
              title="实时动态"
              meta={`${viewLabel} · ${data.feed.length} 条`}
              action={
                <Link href={feedLink({ view })} className="link text-sm">
                  全部动态
                </Link>
              }
            />
            {liveEvents.length > 0 ? (
              <div className="space-y-2.5">
                {liveEvents.map((event) => (
                  <EventCard key={event.id} event={event} />
                ))}
              </div>
            ) : (
              <EmptyState
                icon={Newspaper}
                title="当前视图暂无动态"
                description="尝试切换到「最新」或「关注」，或调整范围。"
              />
            )}
          </section>
        </>
      ) : null}
    </PageWithAside>
  );
}
