"use client";

import { useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { CalendarClock, FolderKanban, Plus, Search } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack } from "@/components/ui/page";
import { post, toApiError, withQuery } from "@/lib/api";
import { fmtDate, fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { listOf, optionalNumber, toText } from "@/lib/normalize";
import { buttonClass, cn } from "@/lib/ui";

type TopicFilter = "all" | "active" | "archived" | "conclusion" | "review_due";

const FILTER_OPTIONS: Array<{ value: TopicFilter; label: string }> = [
  { value: "all", label: "全部" },
  { value: "active", label: "活跃" },
  { value: "archived", label: "已归档" },
  { value: "conclusion", label: "已置顶结论" },
  { value: "review_due", label: "待复查" },
];

export default function TopicsPage() {
  const { scopeId, scopes } = useSession();
  const query = useApi<unknown>(
    withQuery("/topics", { scopeId: scopeId || undefined, includeArchived: true, limit: 100 }),
  );
  const topics = useMemo(() => listOf(query.data), [query.data]);
  const [filter, setFilter] = useState<TopicFilter>("all");
  const [keyword, setKeyword] = useState("");
  const [showForm, setShowForm] = useState(false);
  const [name, setName] = useState("");
  const [question, setQuestion] = useState("");
  const [scope, setScope] = useState(scopeId || scopes[0]?.id || "company");
  const [reviewDate, setReviewDate] = useState("");
  const [pinnedConclusion, setPinnedConclusion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const scopeOptions = useMemo(
    () =>
      scopes.length
        ? scopes.map((entry) => ({ value: entry.id, label: entry.name }))
        : [{ value: "company", label: "默认组织范围" }],
    [scopes],
  );
  const scopeName = (id: string) => scopes.find((entry) => entry.id === id)?.name ?? id;

  const summary = useMemo(() => {
    const now = Date.now();
    return {
      total: topics.length,
      active: topics.filter((topic) => !topic.archived).length,
      archived: topics.filter((topic) => Boolean(topic.archived)).length,
      withConclusion: topics.filter((topic) => Boolean(topic.pinnedConclusion ?? topic.pinned_conclusion)).length,
      reviewDue: topics.filter((topic) => {
        const raw = topic.reviewDate ?? topic.review_date;
        return raw ? new Date(String(raw)).getTime() < now : false;
      }).length,
    };
  }, [topics]);

  const filtered = useMemo(() => {
    const needle = keyword.trim().toLowerCase();
    const now = Date.now();
    return topics.filter((topic) => {
      const archived = Boolean(topic.archived);
      const hasConclusion = Boolean(topic.pinnedConclusion ?? topic.pinned_conclusion);
      const rawReview = topic.reviewDate ?? topic.review_date;
      const reviewDue = rawReview ? new Date(String(rawReview)).getTime() < now : false;
      if (filter === "active" && archived) return false;
      if (filter === "archived" && !archived) return false;
      if (filter === "conclusion" && !hasConclusion) return false;
      if (filter === "review_due" && !reviewDue) return false;
      if (!needle) return true;
      const haystack = [
        toText(topic.name ?? topic.title),
        toText(topic.question),
        toText(topic.description),
        toText(topic.pinnedConclusion ?? topic.pinned_conclusion),
        scopeName(toText(topic.scopeId ?? topic.scope_id)),
      ]
        .join(" ")
        .toLowerCase();
      return haystack.includes(needle);
    });
  }, [topics, filter, keyword, scopes]);

  const createTopic = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    if (!name.trim()) {
      setError("请填写专题名称。");
      return;
    }
    if (!question.trim()) {
      setError("请填写要回答的研究问题。");
      return;
    }
    setBusy(true);
    try {
      await post("/topics", {
        name: name.trim(),
        question: question.trim(),
        description: question.trim(),
        scopeId: scope,
        ...(pinnedConclusion.trim() ? { pinnedConclusion: pinnedConclusion.trim() } : {}),
        ...(reviewDate ? { reviewDate: new Date(`${reviewDate}T23:59:59`).toISOString() } : {}),
      });
      toast.success("专题已创建");
      setName("");
      setQuestion("");
      setPinnedConclusion("");
      setReviewDate("");
      setShowForm(false);
      query.refresh();
    } catch (err) {
      setError(toApiError(err).message || "创建专题失败，请检查权限与输入。");
    } finally {
      setBusy(false);
    }
  };

  return (
    <PageStack>
      <PageHeader
        eyebrow="研究"
        title="专题"
        description="围绕研究问题组织事件：自动匹配、手工收录与手工排除集中管理，手工排除始终优先。"
        meta={
          <>
            <span className="num">{summary.total} 个专题</span>
            <span className="num">{summary.active} 个活跃</span>
            {summary.reviewDue > 0 ? <span className="num text-[var(--warning)]">{summary.reviewDue} 个已过复查日</span> : null}
          </>
        }
        actions={
          <>
            <Button size="sm" className="h-9" onClick={() => setShowForm((value) => !value)}>
              <Plus className="size-3.5" aria-hidden="true" />
              {showForm ? "收起" : "新建专题"}
            </Button>
            <Link href="/trends" className={buttonClass("secondary", "sm", "h-9")}>趋势雷达</Link>
          </>
        }
      />

      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {[
          { label: "活跃专题", value: summary.active, filter: "active" as TopicFilter },
          { label: "已置顶结论", value: summary.withConclusion, filter: "conclusion" as TopicFilter },
          { label: "待复查", value: summary.reviewDue, filter: "review_due" as TopicFilter },
          { label: "已归档", value: summary.archived, filter: "archived" as TopicFilter },
        ].map((card) => (
          <button
            key={card.label}
            type="button"
            onClick={() => setFilter(filter === card.filter ? "all" : card.filter)}
            className={cn(
              "rounded-xl border px-3.5 py-2.5 text-left transition-colors",
              filter === card.filter ? "border-primary/50 bg-primary/5" : "border-border bg-card hover:border-border-strong",
            )}
          >
            <span className="block text-xs text-muted-foreground">{card.label}</span>
            <span className="num mt-0.5 block text-xl font-semibold text-foreground">{card.value}</span>
          </button>
        ))}
      </div>

      {showForm ? (
        <Card size="compact" className="gap-3">
          <CardContent className="space-y-3 px-4 pt-1">
            {error ? <InlineAlert variant="danger" title="专题未创建">{error}</InlineAlert> : null}
            <form onSubmit={createTopic} className="space-y-3">
              <div className="grid gap-3 sm:grid-cols-2">
                <FormField label="专题名称" htmlFor="topic-name" required>
                  <Input id="topic-name" value={name} onChange={setName} placeholder="例如：推理成本" disabled={busy} />
                </FormField>
                <FieldSelect label="所属范围" value={scope} onValueChange={setScope} options={scopeOptions} disabled={busy} />
              </div>
              <FormField label="研究问题" htmlFor="topic-question" required hint="用一句可被事件与证据回答的问题描述专题">
                <Textarea id="topic-question" rows={2} value={question} onChange={(event) => setQuestion(event.target.value)} placeholder="例如：哪些批处理推理方案可以在本地部署并降低成本？" disabled={busy} />
              </FormField>
              <div className="grid gap-3 sm:grid-cols-2">
                <FormField label="置顶结论（可选）" htmlFor="topic-conclusion">
                  <Input id="topic-conclusion" value={pinnedConclusion} onChange={setPinnedConclusion} placeholder="经确认的结论，可稍后补充" disabled={busy} />
                </FormField>
                <FormField label="复查日（可选）" htmlFor="topic-review">
                  <Input id="topic-review" type="date" value={reviewDate} onChange={setReviewDate} disabled={busy} />
                </FormField>
              </div>
              <div className="flex justify-end gap-2">
                <Button variant="secondary" size="sm" type="button" onClick={() => setShowForm(false)} disabled={busy}>取消</Button>
                <Button type="submit" size="sm" disabled={busy}>{busy ? "正在创建…" : "创建专题"}</Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      <div className="flex flex-wrap items-center gap-2">
        <div className="flex flex-wrap gap-1.5">
          {FILTER_OPTIONS.map((option) => (
            <button
              key={option.value}
              type="button"
              onClick={() => setFilter(option.value)}
              className={cn(
                "rounded-full border px-3 py-1.5 text-xs transition-colors",
                filter === option.value ? "border-primary/50 bg-primary/10 text-primary" : "border-border bg-card text-muted-foreground hover:text-foreground",
              )}
            >
              {option.label}
            </button>
          ))}
        </div>
        <div className="ml-auto w-full max-w-xs">
          <Input value={keyword} onChange={setKeyword} placeholder="筛选名称、问题、结论或范围" aria-label="筛选专题" leftIcon={<Search aria-hidden="true" />} />
        </div>
      </div>

      {query.loading && !query.data ? <LoadingState label="正在读取专题…" rows={4} /> : query.error && !query.data ? (
        <ErrorState error={query.error} onRetry={query.refresh} />
      ) : filtered.length === 0 ? (
        <EmptyState
          icon={FolderKanban}
          title={topics.length === 0 ? "当前范围还没有专题" : "当前条件没有匹配的专题"}
          description={topics.length === 0 ? "新建专题，设置研究问题、复查日与结论；也可以前往团队空间查看共享专题。" : "切换筛选或清空关键词。"}
          action={topics.length === 0 ? <Button size="sm" onClick={() => setShowForm(true)}>新建专题</Button> : <Button variant="secondary" size="sm" onClick={() => { setFilter("all"); setKeyword(""); }}>清除筛选</Button>}
        />
      ) : (
        <div className="grid gap-3 lg:grid-cols-2">
          {filtered.map((topic, index) => {
            const id = toText(topic.id, `topic-${index}`);
            const rawReview = topic.reviewDate ?? topic.review_date;
            const reviewDue = rawReview ? new Date(String(rawReview)).getTime() < Date.now() : false;
            const eventCount = optionalNumber(topic.eventCount ?? topic.event_count) ?? 0;
            return (
              <Link key={id} href={`/topics/${encodeURIComponent(id)}`} className="group block">
                <Card size="compact" interactive className="h-full gap-2.5 py-4 transition-colors group-hover:border-border-strong">
                  <CardContent className="space-y-2 px-4">
                    <div className="flex items-start justify-between gap-2">
                      <h2 className="text-[15px] font-semibold leading-6 text-foreground group-hover:text-[var(--primary)]">{toText(topic.name ?? topic.title, "未命名专题")}</h2>
                      <div className="flex shrink-0 flex-wrap justify-end gap-1">
                        {topic.archived ? <span className="chip">已归档</span> : <span className="chip">活跃</span>}
                        {reviewDue ? <span className="chip border-[color-mix(in_oklab,var(--warning)_35%,var(--border))] text-[var(--warning)]">待复查</span> : null}
                      </div>
                    </div>
                    <p className="line-clamp-2 text-sm leading-6 text-muted-foreground">{toText(topic.question ?? topic.description, "暂无研究问题")}</p>
                    {topic.pinnedConclusion || topic.pinned_conclusion ? (
                      <p className="line-clamp-2 rounded-lg border-l-2 border-primary/40 bg-primary/5 px-3 py-2 text-xs leading-5 text-foreground/80">
                        结论：{toText(topic.pinnedConclusion ?? topic.pinned_conclusion)}
                      </p>
                    ) : (
                      <p className="rounded-lg border border-dashed border-border px-3 py-2 text-xs text-muted-foreground">尚未置顶结论</p>
                    )}
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                      <span>{scopeName(toText(topic.scopeId ?? topic.scope_id))}</span>
                      <span className="num">{eventCount} 条事件</span>
                      {rawReview ? (
                        <span className={cn("num inline-flex items-center gap-1", reviewDue && "text-[var(--warning)]")}>
                          <CalendarClock className="size-3" aria-hidden="true" />
                          {reviewDue ? "已过复查日：" : "复查日："}{fmtDate(rawReview)}
                        </span>
                      ) : <span>未设置复查日</span>}
                      {topic.updatedAt || topic.updated_at ? <span>更新于 {fmtDateTime(topic.updatedAt ?? topic.updated_at)}</span> : null}
                    </div>
                  </CardContent>
                </Card>
              </Link>
            );
          })}
        </div>
      )}
    </PageStack>
  );
}
