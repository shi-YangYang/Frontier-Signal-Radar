"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft, Pencil, Plus, RotateCcw, ShieldX } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, CardHeader, CardTitle, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState } from "@/components/ui/feedback";
import { EventCard } from "@/components/ui/event-card";
import { FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { ApiError, fieldError, patch, post, toApiError } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import {
  asEvent,
  isRecord,
  normalizeEvents,
  optionalNumber,
  optionalText,
  toRecord,
  toText,
  type AnyRecord,
  type EventItem,
} from "@/lib/normalize";

function unwrapEntries(value: unknown): EventItem[] {
  const raw = Array.isArray(value) ? value : [];
  const out: EventItem[] = [];
  for (const entry of raw) {
    const record = toRecord(entry);
    const inner = isRecord(record.event) ? record.event : record;
    const event = asEvent(inner);
    if (!event) continue;
    out.push({
      ...event,
      topicMode: record.mode ?? record.includeMode ?? record.include_mode ?? event.topicMode ?? event.topic_mode,
      topicExcluded: record.excluded ?? event.topicExcluded ?? event.topic_excluded,
      topicReason: record.reason ?? record.excludeReason ?? record.exclude_reason ?? event.topicReason,
    });
  }
  return out;
}

function parseTopic(payload: unknown) {
  const root = toRecord(payload);
  const topic = isRecord(root.topic) ? root.topic : root;
  const eventsRaw = root.events ?? root.items ?? topic.events ?? [];
  const explicitAuto = unwrapEntries(root.autoMatched ?? root.auto_matched ?? root.autoEvents ?? root.auto_events ?? root.auto ?? []);
  const explicitManual = unwrapEntries(root.manualEvents ?? root.manual_events ?? root.manual ?? []);
  const explicitExcluded = unwrapEntries(root.excludedEvents ?? root.excluded_events ?? root.excluded ?? []);
  const all = unwrapEntries(eventsRaw);
  const hasExplicit = ["autoMatched", "auto_matched", "autoEvents", "auto_events", "auto", "manual", "manualEvents", "manual_events", "excluded", "excludedEvents", "excluded_events"].some((key) => Array.isArray(root[key]));
  const excluded = hasExplicit
    ? explicitExcluded
    : all.filter((event) => Boolean(event.topicExcluded ?? event.topic_excluded) || toText(event.topicMode) === "excluded");
  const excludedIds = new Set(excluded.map((event) => event.id));
  const active = all.filter((event) => !excludedIds.has(event.id) && !event.topicExcluded);
  const manual = hasExplicit ? explicitManual : active.filter((event) => toText(event.topicMode) === "manual");
  const auto = hasExplicit ? explicitAuto : active.filter((event) => toText(event.topicMode) !== "manual");
  return { topic, auto, manual, excluded };
}

export default function TopicDetailPage() {
  const params = useParams<{ id: string }>();
  const raw = params?.id;
  const id = useMemo(() => {
    const value = Array.isArray(raw) ? raw[0] : raw ?? "";
    try { return decodeURIComponent(value); } catch { return value; }
  }, [raw]);
  const { scopeId } = useSession();
  const query = useApi<unknown>(id ? `/topics/${encodeURIComponent(id)}` : null);
  const parsed = useMemo(() => (query.data ? parseTopic(query.data) : null), [query.data]);
  const [editing, setEditing] = useState(false);
  const [question, setQuestion] = useState("");
  const [description, setDescription] = useState("");
  const [conclusion, setConclusion] = useState("");
  const [reviewDate, setReviewDate] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [eventId, setEventId] = useState("");
  const [eventBusy, setEventBusy] = useState(false);
  const [eventError, setEventError] = useState<string | null>(null);

  useEffect(() => {
    setEditing(false);
    setError(null);
    setEventError(null);
  }, [id]);

  const openEdit = () => {
    if (!parsed) return;
    const topic = parsed.topic;
    setQuestion(toText(topic.question));
    setDescription(toText(topic.description));
    setConclusion(toText(topic.pinnedConclusion ?? topic.pinned_conclusion));
    const dateRaw = topic.reviewDate ?? topic.review_date;
    setReviewDate(typeof dateRaw === "string" ? dateRaw.slice(0, 10) : "");
    setEditing(true);
    setError(null);
  };

  const saveTopic = async (event: FormEvent) => {
    event.preventDefault();
    if (!question.trim()) {
      setError(new ApiError("研究问题不能为空", { status: 422, fieldErrors: { question: ["请填写研究问题"] } }));
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await patch(`/topics/${encodeURIComponent(id)}`, {
        question: question.trim(),
        description: description.trim(),
        pinnedConclusion: conclusion.trim(),
        reviewDate: reviewDate ? new Date(`${reviewDate}T00:00:00`).toISOString() : null,
      });
      toast.success("专题已更新");
      setEditing(false);
      query.refresh();
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setSaving(false);
    }
  };

  const includeOrExclude = async (targetId: string, excluded: boolean) => {
    const trimmed = targetId.trim();
    if (!trimmed) {
      setEventError("请输入事件 ID");
      return;
    }
    setEventBusy(true);
    setEventError(null);
    try {
      await post(`/topics/${encodeURIComponent(id)}/events`, { eventId: trimmed, excluded });
      toast.success(excluded ? "已手工排除该事件" : "已收入专题");
      setEventId("");
      query.refresh();
    } catch (err) {
      setEventError(toApiError(err).message || "操作失败，请稍后重试。");
    } finally {
      setEventBusy(false);
    }
  };

  if (query.loading && !parsed) {
    return <PageStack><Link href="/topics" className="link inline-flex w-fit items-center gap-1.5 text-sm"><ArrowLeft className="size-3.5" aria-hidden="true" />返回专题</Link><LoadingState label="正在读取专题…" rows={5} /></PageStack>;
  }
  if (query.error && !parsed) {
    return <PageStack><Link href="/topics" className="link inline-flex w-fit items-center gap-1.5 text-sm"><ArrowLeft className="size-3.5" aria-hidden="true" />返回专题</Link><ErrorState error={query.error} onRetry={query.refresh} /></PageStack>;
  }
  if (!parsed) {
    return <EmptyState title="内容不可用或无权访问" description="请确认专题链接是否正确。" action={<Link href="/topics" className="link text-sm">返回专题</Link>} />;
  }

  const { topic, auto, manual, excluded } = parsed;
  const topicId = toText(topic.id, id);
  const ownerId = optionalText(topic.ownerId ?? topic.owner_id);
  const pinned = optionalText(topic.pinnedConclusion ?? topic.pinned_conclusion);
  const questionError = fieldError(error, "question");
  const conclusionError = fieldError(error, "pinnedConclusion");
  const reviewError = fieldError(error, "reviewDate");

  return (
    <PageStack>
      <Link href="/topics" className="link inline-flex w-fit items-center gap-1.5 text-sm">
        <ArrowLeft className="size-3.5" aria-hidden="true" />
        返回专题
      </Link>
      <PageHeader
        eyebrow={<>专题{topic.archived ? " · 已归档（停止匹配）" : ""}</>}
        title={toText(topic.name ?? topic.title, "未命名专题")}
        description={toText(topic.description) || undefined}
        actions={
          <Button variant="secondary" size="sm" className="h-9" onClick={openEdit}>
            <Pencil className="size-3.5" aria-hidden="true" />
            编辑专题
          </Button>
        }
        meta={
          <>
            {ownerId ? <span>负责人 {ownerId}</span> : null}
            <span>范围 {toText(topic.scopeId ?? topic.scope_id ?? scopeId, "—")}</span>
            {topic.reviewDate || topic.review_date ? <span>复查日 {fmtDate(topic.reviewDate ?? topic.review_date)}</span> : <span>未设置复查日</span>}
            <span>自动匹配 {auto.length} · 手工收录 {manual.length} · 已排除 {excluded.length}</span>
          </>
        }
      />

      {query.error ? <InlineAlert variant="warning" title="刷新失败，显示的是上次内容">{query.error.message}</InlineAlert> : null}
      {error && (questionError || conclusionError || reviewError) ? (
        <InlineAlert variant="danger" title="专题未保存">{questionError ?? conclusionError ?? reviewError ?? error.message}</InlineAlert>
      ) : error ? (
        <InlineAlert variant="danger" title="专题未保存">{error.message}</InlineAlert>
      ) : null}

      {editing ? (
        <Card size="compact" className="gap-4">
          <CardHeader className="px-4 sm:px-5"><CardTitle as="h2" className="text-base font-semibold">编辑研究问题与结论</CardTitle></CardHeader>
          <CardContent className="px-4 sm:px-5">
            <form onSubmit={saveTopic} className="space-y-3">
              <FormField label="研究问题" htmlFor="topic-detail-question" required error={questionError}>
                <Textarea id="topic-detail-question" rows={2} value={question} onChange={(event) => setQuestion(event.target.value)} disabled={saving} />
              </FormField>
              <FormField label="说明" htmlFor="topic-detail-description">
                <Input id="topic-detail-description" value={description} onChange={setDescription} disabled={saving} />
              </FormField>
              <FormField label="置顶结论" htmlFor="topic-detail-conclusion" error={conclusionError}>
                <Textarea id="topic-detail-conclusion" rows={3} value={conclusion} onChange={(event) => setConclusion(event.target.value)} disabled={saving} />
              </FormField>
              <FormField label="复查日" htmlFor="topic-detail-review" error={reviewError}>
                <input id="topic-detail-review" type="date" className="native-field max-w-xs" value={reviewDate} onChange={(event) => setReviewDate(event.target.value)} disabled={saving} />
              </FormField>
              <div className="flex flex-wrap justify-end gap-2">
                <Button variant="secondary" size="sm" type="button" onClick={() => setEditing(false)} disabled={saving}>取消</Button>
                <Button type="submit" size="sm" disabled={saving}>{saving ? "正在保存…" : "保存修改"}</Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      <Card size="compact" className="gap-3">
        <CardHeader className="px-4 sm:px-5">
          <CardTitle as="h2" className="text-base font-semibold">研究问题与置顶结论</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3 px-4 sm:px-5">
          <p className="text-[15px] leading-7 text-foreground">{toText(topic.question, "尚未设置研究问题")}</p>
          {pinned ? (
            <div className="rounded-xl border border-[color-mix(in_oklab,var(--primary)_25%,var(--border))] bg-primary/5 px-4 py-3">
              <p className="eyebrow text-[var(--primary)]">当前置顶结论</p>
              <p className="prose-fragment mt-1.5 text-sm leading-6 text-foreground/90">{pinned}</p>
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">尚未形成置顶结论。</p>
          )}
        </CardContent>
      </Card>

      <Card size="compact" className="gap-3">
        <CardHeader className="px-4 sm:px-5">
          <CardTitle as="h2" className="text-base font-semibold">手工收录与排除</CardTitle>
          <p className="text-xs leading-5 text-muted-foreground">手工排除优先于自动匹配与手工收录；移除排除后，事件会恢复显示。</p>
        </CardHeader>
        <CardContent className="space-y-2.5 px-4 sm:px-5">
          {eventError ? <InlineAlert variant="danger" title="操作未完成">{eventError}</InlineAlert> : null}
          <div className="flex flex-col gap-2 sm:flex-row">
            <div className="min-w-0 flex-1">
              <Input value={eventId} onChange={setEventId} placeholder="输入事件 ID" aria-label="事件 ID" disabled={eventBusy} />
            </div>
            <div className="flex shrink-0 gap-2">
              <Button size="sm" onClick={() => void includeOrExclude(eventId, false)} disabled={eventBusy}>
                <Plus className="size-3.5" aria-hidden="true" />
                收录
              </Button>
              <Button variant="secondary" size="sm" onClick={() => void includeOrExclude(eventId, true)} disabled={eventBusy}>
                <ShieldX className="size-3.5" aria-hidden="true" />
                排除
              </Button>
            </div>
          </div>
        </CardContent>
      </Card>

      {excluded.length > 0 ? (
        <section className="space-y-3" aria-labelledby="topic-excluded">
          <SectionHeading id="topic-excluded" title="手工排除" meta={`${excluded.length} 条 · 优先于收录规则`} />
          <div className="grid gap-3 lg:grid-cols-2">
            {excluded.map((event) => (
              <EventCard
                key={event.id}
                event={event}
                showFavorite={false}
                footer={
                  <Button variant="secondary" size="sm" onClick={() => void includeOrExclude(event.id, false)} disabled={eventBusy}>
                    <RotateCcw className="size-3.5" aria-hidden="true" />
                    移除排除并恢复
                  </Button>
                }
              />
            ))}
          </div>
        </section>
      ) : null}

      <div className="grid gap-5 lg:grid-cols-2">
        <section className="page-stack" aria-labelledby="topic-manual">
          <SectionHeading id="topic-manual" title="手工收录" meta={`${manual.length} 条`} />
          {manual.length === 0 ? <EmptyState title="暂无手工收录事件" description="在上方输入事件 ID，将重点事件收入专题。" /> : manual.map((event) => <EventCard key={event.id} event={event} />)}
        </section>
        <section className="page-stack" aria-labelledby="topic-auto">
          <SectionHeading id="topic-auto" title="自动匹配" meta={`${auto.length} 条`} />
          {auto.length === 0 ? <EmptyState title="暂无自动匹配事件" description="符合纳入条件且未被排除的事件会出现在这里。" /> : auto.map((event) => <EventCard key={event.id} event={event} />)}
        </section>
      </div>
      <p className="text-xs text-muted-foreground">专题编号：{topicId}</p>
    </PageStack>
  );
}
