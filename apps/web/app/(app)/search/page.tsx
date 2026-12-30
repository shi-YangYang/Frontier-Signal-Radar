"use client";

import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import Link from "next/link";
import { FilterX, Save, Search as SearchIcon, X } from "lucide-react";
import { useSession } from "@/components/providers";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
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
import { FieldSelect, FormField, Input } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { fieldError, isApiError, post, toApiError, type ApiError } from "@/lib/api";
import { fmtDateTime, fmtNumber, safeExternalUrl } from "@/lib/format";
import { rightsLabel } from "@/lib/labels";
import {
  asEvent,
  isRecord,
  normalizeEvents,
  optionalText,
  textList,
  toRecord,
  toText,
  type AnyRecord,
  type EventItem,
} from "@/lib/normalize";

const SORT_OPTIONS = [
  { value: "relevance", label: "相关性" },
  { value: "latest", label: "最新" },
  { value: "importance", label: "重要性" },
];

type SearchGroup = { total: number; items: AnyRecord[] };
type SearchGroups = {
  events: { total: number; items: EventItem[] };
  posts: SearchGroup;
  entities: SearchGroup;
  reports: SearchGroup;
  tasks: SearchGroup;
};
type SearchResult = { explained: string[]; groups: SearchGroups };

function explanationList(value: unknown): string[] {
  if (!Array.isArray(value)) return textList(value);
  const out: string[] = [];
  for (const entry of value) {
    if (typeof entry === "string" || typeof entry === "number") {
      out.push(String(entry));
    } else if (isRecord(entry)) {
      const text =
        optionalText(entry.label) ??
        optionalText(entry.text) ??
        optionalText(entry.description) ??
        optionalText(entry.message);
      if (text) {
        out.push(text);
      } else {
        const parts = Object.entries(entry)
          .filter(([, item]) => typeof item === "string" || typeof item === "number" || typeof item === "boolean")
          .map(([key, item]) => `${key}=${String(item)}`);
        if (parts.length) out.push(parts.join(" · "));
      }
    }
  }
  return out;
}

function groupOf(value: unknown): SearchGroup {
  if (Array.isArray(value)) return { total: value.length, items: value.map(toRecord) };
  const record = toRecord(value);
  const items = Array.isArray(record.items)
    ? record.items.map(toRecord)
    : Array.isArray(record.results)
      ? record.results.map(toRecord)
      : [];
  const total = typeof record.total === "number" ? record.total : items.length;
  return { total, items };
}

function parseSearch(payload: unknown): SearchResult {
  const root = toRecord(payload);
  const groupsRaw = toRecord(root.groups ?? root);
  const eventGroup = groupOf(groupsRaw.events ?? root.events);
  const events = eventGroup.items
    .map((item) => asEvent(isRecord(item.event) ? item.event : item))
    .filter((event): event is EventItem => Boolean(event));
  return {
    explained: explanationList(root.explained ?? root.explanations),
    groups: {
      events: { ...eventGroup, items: events.length ? events : normalizeEvents(eventGroup.items) },
      posts: groupOf(groupsRaw.posts ?? root.posts),
      entities: groupOf(groupsRaw.entities ?? root.entities),
      reports: groupOf(groupsRaw.reports ?? root.reports),
      tasks: groupOf(groupsRaw.tasks ?? root.tasks),
    },
  };
}

function totalOf(result: SearchResult): number {
  return Object.values(result.groups).reduce((sum, group) => sum + group.total, 0);
}

export default function SearchPage() {
  const { scopeId, views, refresh: refreshSession } = useSession();
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState("relevance");
  const [result, setResult] = useState<SearchResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [inputError, setInputError] = useState<string | undefined>();
  const [savingView, setSavingView] = useState(false);
  const [showSave, setShowSave] = useState(false);
  const [viewName, setViewName] = useState("");
  const [saveError, setSaveError] = useState<string | undefined>();
  const initializedRef = useRef(false);

  const runSearch = async (q: string, sortValue: string) => {
    const trimmed = q.trim();
    setError(null);
    setInputError(undefined);
    if (!trimmed) {
      setInputError("请输入搜索关键词");
      setResult(null);
      return;
    }
    setLoading(true);
    setResult(null);
    try {
      const response = await post<unknown>("/search", {
        q: trimmed,
        sort: sortValue,
        limit: 10,
        filters: scopeId ? { scopeId } : {},
      });
      setResult(parseSearch(response.data));
    } catch (err) {
      const apiError = toApiError(err);
      setError(apiError);
      const located =
        fieldError(apiError, "q", "query") ??
        Object.values(apiError.fieldErrors).flat()[0] ??
        (apiError.status === 422 ? apiError.message : undefined);
      if (located) setInputError(located);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (initializedRef.current) return;
    initializedRef.current = true;
    const params = new URLSearchParams(window.location.search);
    const q = params.get("q") ?? "";
    const s = params.get("sort");
    const initialSort = s && SORT_OPTIONS.some((option) => option.value === s) ? s : "relevance";
    setQuery(q);
    setSort(initialSort);
    if (q.trim()) void runSearch(q, initialSort);
    // Only run once on entry; subsequent searches are explicit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setShowSave(false);
    void runSearch(query, sort);
  };

  const clearAll = () => {
    setQuery("");
    setSort("relevance");
    setResult(null);
    setError(null);
    setInputError(undefined);
    setShowSave(false);
    window.history.replaceState(null, "", "/search");
  };

  const searchViews = useMemo(
    () => views.filter((view) => toText(view.kind, "search") === "search"),
    [views],
  );

  const saveView = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setSaveError(undefined);
    if (!viewName.trim()) {
      setSaveError("请填写视图名称");
      return;
    }
    if (!query.trim()) {
      setSaveError("请先输入搜索关键词");
      return;
    }
    setSavingView(true);
    try {
      await post("/views", {
        name: viewName.trim(),
        kind: "search",
        query: { q: query.trim(), sort, filters: scopeId ? { scopeId } : {} },
      });
      toast.success("搜索视图已保存");
      setViewName("");
      setShowSave(false);
      await refreshSession();
    } catch (err) {
      setSaveError(toApiError(err).message || "保存失败，请稍后重试。");
    } finally {
      setSavingView(false);
    }
  };

  const applySavedView = (view: AnyRecord) => {
    const q = toRecord(view.query);
    const nextQuery = toText(q.q ?? q.query ?? view.q);
    const candidateSort = toText(q.sort ?? view.sort);
    const nextSort = SORT_OPTIONS.some((option) => option.value === candidateSort)
      ? candidateSort
      : "relevance";
    setQuery(nextQuery);
    setSort(nextSort);
    void runSearch(nextQuery, nextSort);
  };

  const total = result ? totalOf(result) : 0;

  return (
    <PageStack>
      <PageHeader
        eyebrow="检索"
        title="搜索"
        description="跨事件、原始资讯、实体、报告与任务检索；结果只包含当前账号可访问的内容。"
      />

      <Card size="compact" className="gap-4">
        <CardContent className="space-y-3 px-4 pt-1 sm:px-5">
          <form onSubmit={submit} className="flex flex-col gap-2.5 sm:flex-row sm:items-start">
            <div className="min-w-0 flex-1">
              <Input
                value={query}
                onChange={(value) => {
                  setQuery(value);
                  if (inputError) setInputError(undefined);
                }}
                placeholder='搜索事件、来源、实体或主题，例如："AI 芯片" -融资 source:arxiv'
                aria-label="搜索查询"
                leftIcon={<SearchIcon aria-hidden="true" />}
                error={inputError}
                autoComplete="off"
                spellCheck={false}
              />
            </div>
            <div className="flex shrink-0 items-start gap-2">
              <div className="w-[112px]">
                <FieldSelect
                  value={sort}
                  onValueChange={setSort}
                  options={SORT_OPTIONS}
                  ariaLabel="结果排序"
                />
              </div>
              <Button type="submit" disabled={loading}>
                {loading ? "正在搜索…" : "搜索"}
              </Button>
            </div>
          </form>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <p className="text-xs leading-5 text-muted-foreground">
              支持空格分词、双引号短语、减号排除，以及 source / entity / topic / lang / after / before 字段。
            </p>
            <div className="flex flex-wrap items-center gap-2">
              {query || sort !== "relevance" || result ? (
                <Button variant="ghost" size="sm" onClick={clearAll}>
                  <FilterX className="size-3.5" aria-hidden="true" />
                  清除筛选
                </Button>
              ) : null}
              <Button
                variant="secondary"
                size="sm"
                onClick={() => setShowSave((value) => !value)}
                disabled={!query.trim()}
              >
                <Save className="size-3.5" aria-hidden="true" />
                保存视图
              </Button>
            </div>
          </div>

          {showSave ? (
            <form
              onSubmit={saveView}
              className="flex flex-col gap-2 rounded-xl border border-border bg-background/60 p-3 sm:flex-row sm:items-start"
            >
              <div className="min-w-0 flex-1">
                <FormField label="视图名称" htmlFor="saved-view-name" error={saveError}>
                  <Input
                    id="saved-view-name"
                    value={viewName}
                    onChange={setViewName}
                    placeholder="例如：具身智能周跟踪"
                    disabled={savingView}
                  />
                </FormField>
              </div>
              <div className="flex shrink-0 gap-2 sm:mt-6">
                <Button variant="secondary" size="sm" type="button" onClick={() => setShowSave(false)} disabled={savingView}>
                  取消
                </Button>
                <Button size="sm" type="submit" disabled={savingView}>
                  {savingView ? "正在保存…" : "保存"}
                </Button>
              </div>
            </form>
          ) : null}

          {searchViews.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5 border-t border-border/70 pt-3">
              <span className="mr-1 text-xs text-muted-foreground">已保存：</span>
              {searchViews.map((view) => (
                <button
                  key={toText(view.id)}
                  type="button"
                  onClick={() => applySavedView(view)}
                  className="chip hover:border-border-strong hover:text-foreground"
                >
                  {toText(view.name, "未命名视图")}
                </button>
              ))}
            </div>
          ) : null}
        </CardContent>
      </Card>

      {error && error.status !== 422 ? (
        <ErrorState
          error={error}
          title="搜索暂时不可用"
          onRetry={() => void runSearch(query, sort)}
        />
      ) : error && error.status === 422 && !inputError ? (
        <InlineAlert variant="danger" title="查询条件有误">
          {error.message}。输入内容已保留，可修改后重试。
        </InlineAlert>
      ) : null}

      {loading ? (
        <LoadingState label="正在检索授权内容…" rows={5} />
      ) : !result && !error && !loading ? (
        <EmptyState
          icon={SearchIcon}
          title="输入关键词开始检索"
          description="可以搜索事件标题与摘要、来源原文、实体名称、报告或任务，并使用字段条件缩小范围。"
        />
      ) : result ? (
        total === 0 && !error ? (
          <EmptyState
            icon={SearchIcon}
            title="当前条件没有匹配的事件"
            description="这不是系统错误。可以清除筛选、减少关键词，或检查查询语法后重试。"
            action={
              <Button variant="secondary" size="sm" onClick={clearAll}>
                <X className="size-3.5" aria-hidden="true" />
                清除筛选
              </Button>
            }
          />
        ) : (
          <>
            <div className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
              <span className="num font-medium text-foreground">共 {fmtNumber(total)} 条结果</span>
              {result.explained.map((item, index) => (
                <span key={`${item}-${index}`} className="chip">
                  {item}
                </span>
              ))}
            </div>

            {result.groups.events.total > 0 ? (
              <section className="space-y-3" aria-labelledby="search-events">
                <SectionHeading id="search-events" title="事件" meta={`${result.groups.events.total} 条`} />
                <div className="space-y-2.5">
                  {result.groups.events.items.map((event) => (
                    <EventCard key={event.id} event={event} />
                  ))}
                </div>
              </section>
            ) : null}

            {result.groups.posts.total > 0 ? (
              <section className="space-y-3" aria-labelledby="search-posts">
                <SectionHeading id="search-posts" title="原始资讯" meta={`${result.groups.posts.total} 条`} />
                <Card size="compact" className="gap-0 py-1">
                  <CardContent className="divide-y divide-border px-4 sm:px-5">
                    {result.groups.posts.items.map((post, index) => {
                      const url = safeExternalUrl(post.canonicalUrl ?? post.canonical_url ?? post.url);
                      const rights = toText(post.contentLevel ?? post.content_level ?? post.rights);
                      const title = toText(post.title ?? post.headline, "未命名资讯");
                      return (
                        <div key={toText(post.id, `post-${index}`)} className="py-3">
                          <div className="flex flex-wrap items-center gap-2">
                            {rights ? <span className="chip">{rightsLabel(rights)}</span> : null}
                            <span className="text-xs text-muted-foreground">
                              {toText(post.sourceName ?? post.source_name ?? toRecord(post.source).name ?? post.sourceId, "来源未知")}
                              {" · "}
                              {fmtDateTime(post.publishedAt ?? post.published_at ?? post.observedAt)}
                            </span>
                          </div>
                          <p className="mt-1.5 text-sm font-medium leading-6 text-foreground">
                            {url ? (
                              <a href={url} target="_blank" rel="noopener noreferrer" className="link">
                                {title}
                              </a>
                            ) : (
                              title
                            )}
                          </p>
                          {rights !== "link_only" && (post.summary || post.excerpt) ? (
                            <p className="mt-1 line-clamp-2 text-sm leading-6 text-muted-foreground">
                              {toText(post.summary ?? post.excerpt)}
                            </p>
                          ) : null}
                        </div>
                      );
                    })}
                  </CardContent>
                </Card>
              </section>
            ) : null}

            {result.groups.entities.total > 0 ? (
              <section className="space-y-3" aria-labelledby="search-entities">
                <SectionHeading id="search-entities" title="实体" meta={`${result.groups.entities.total} 条`} />
                <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  {result.groups.entities.items.map((entity, index) => {
                    const id = toText(entity.id, `entity-${index}`);
                    return (
                      <Link
                        key={id}
                        href={`/entities/${encodeURIComponent(id)}`}
                        className="rounded-xl border border-border bg-card px-4 py-3 transition-colors hover:border-border-strong"
                      >
                        <p className="text-sm font-semibold text-foreground">
                          {toText(entity.canonicalName ?? entity.canonical_name ?? entity.name, "未命名实体")}
                        </p>
                        <p className="mt-1 text-xs text-muted-foreground">
                          {toText(entity.type, "实体")}
                          {entity.domain ? ` · ${toText(entity.domain)}` : ""}
                        </p>
                      </Link>
                    );
                  })}
                </div>
              </section>
            ) : null}

            {result.groups.reports.total > 0 || result.groups.tasks.total > 0 ? (
              <div className="grid gap-5 lg:grid-cols-2">
                {result.groups.reports.total > 0 ? (
                  <section className="space-y-3" aria-labelledby="search-reports">
                    <SectionHeading id="search-reports" title="报告" meta={`${result.groups.reports.total} 条`} />
                    <Card size="compact" className="gap-0 py-1">
                      <CardContent className="divide-y divide-border px-4">
                        {result.groups.reports.items.map((report, index) => (
                          <div key={toText(report.id, `report-${index}`)} className="flex items-center justify-between gap-3 py-3">
                            <Link href="/reports" className="min-w-0 text-sm font-medium text-foreground hover:text-[var(--primary)]">
                              <span className="line-clamp-2">{toText(report.title, "未命名报告")}</span>
                            </Link>
                            <StatusBadge kind="report" value={report.status} />
                          </div>
                        ))}
                      </CardContent>
                    </Card>
                  </section>
                ) : null}
                {result.groups.tasks.total > 0 ? (
                  <section className="space-y-3" aria-labelledby="search-tasks">
                    <SectionHeading id="search-tasks" title="任务" meta={`${result.groups.tasks.total} 条`} />
                    <Card size="compact" className="gap-0 py-1">
                      <CardContent className="divide-y divide-border px-4">
                        {result.groups.tasks.items.map((task, index) => (
                          <div key={toText(task.id, `task-${index}`)} className="flex items-center justify-between gap-3 py-3">
                            <Link href="/tasks" className="min-w-0 text-sm font-medium text-foreground hover:text-[var(--primary)]">
                              <span className="line-clamp-2">{toText(task.title, "未命名任务")}</span>
                            </Link>
                            <StatusBadge kind="task" value={task.status} />
                          </div>
                        ))}
                      </CardContent>
                    </Card>
                  </section>
                ) : null}
              </div>
            ) : null}
          </>
        )
      ) : null}
    </PageStack>
  );
}
