"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft, CheckCircle2, GitCompareArrows, Layers3, Plus } from "lucide-react";
import { useSession } from "@/components/providers";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Timeline,
  toast,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge, VerificationBadge } from "@/components/ui/feedback";
import { EventCard } from "@/components/ui/event-card";
import { Input } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { post, toApiError, type ApiError } from "@/lib/api";
import { fmtDate, fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { rightsLabel } from "@/lib/labels";
import {
  asEvent,
  eventTitle,
  isRecord,
  listOf,
  optionalText,
  toRecord,
  toText,
  type AnyRecord,
  type EventItem,
} from "@/lib/normalize";

function parseEntity(payload: unknown) {
  const root = toRecord(payload);
  const entity = isRecord(root.entity) ? root.entity : root;
  const aliasesRaw = root.aliases ?? entity.aliases ?? [];
  const aliases = Array.isArray(aliasesRaw)
    ? aliasesRaw.map((entry) => toText(isRecord(entry) ? entry.alias ?? entry.name ?? entry.value : entry)).filter(Boolean)
    : [];
  const productsRaw = root.products ?? entity.products ?? root.relations ?? [];
  const products = Array.isArray(productsRaw) ? productsRaw.map(toRecord) : [];
  const eventsRaw = root.events ?? root.timeline ?? entity.events ?? root.items ?? [];
  const events: EventItem[] = [];
  for (const entry of Array.isArray(eventsRaw) ? eventsRaw : []) {
    const record = toRecord(entry);
    const event = asEvent(isRecord(record.event) ? record.event : record);
    if (event) events.push({ ...event, topicReason: record.reason ?? record.note });
  }
  const sourcesRaw = root.sources ?? root.evidenceSources ?? entity.sources ?? [];
  return { entity, aliases, products, events, sources: Array.isArray(sourcesRaw) ? sourcesRaw.map(toRecord) : [] };
}

function ProductTree({ products, parentId = null, depth = 0 }: { products: AnyRecord[]; parentId?: string | null; depth?: number }) {
  const children = products.filter((product) => {
    const parent = optionalText(product.parentId ?? product.parent_id);
    return parentId === null ? !parent || !products.some((item) => optionalText(item.id) === parent) : parent === parentId;
  });
  if (children.length === 0) return null;
  return (
    <ul className={depth > 0 ? "ml-4 border-l border-border pl-4" : ""}>
      {children.map((product, index) => {
        const id = toText(product.id, `product-${depth}-${index}`);
        return (
          <li key={id} className="py-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium text-foreground">{toText(product.canonicalName ?? product.canonical_name ?? product.name ?? product.title, "未命名产品")}</span>
              {optionalText(product.type ?? product.kind ?? product.relation) ? <span className="chip">{toText(product.type ?? product.kind ?? product.relation)}</span> : null}
              {optionalText(product.domain) ? <span className="text-xs text-muted-foreground">{toText(product.domain)}</span> : null}
            </div>
            {optionalText(product.description) ? <p className="mt-0.5 text-sm leading-6 text-muted-foreground">{toText(product.description)}</p> : null}
            <ProductTree products={products} parentId={optionalText(product.id) ?? null} depth={depth + 1} />
          </li>
        );
      })}
    </ul>
  );
}

export default function EntityDetailPage() {
  const params = useParams<{ id: string }>();
  const rawParam = params?.id;
  const id = useMemo(() => {
    const value = Array.isArray(rawParam) ? rawParam[0] : rawParam ?? "";
    try { return decodeURIComponent(value); } catch { return value; }
  }, [rawParam]);
  const { watches, refresh: refreshSession } = useSession();
  const query = useApi<unknown>(id ? `/entities/${encodeURIComponent(id)}` : null);
  const parsed = useMemo(() => (query.data ? parseEntity(query.data) : null), [query.data]);
  const [selectedTimeline, setSelectedTimeline] = useState<string | null>(null);
  const [compareIds, setCompareIds] = useState(id);
  const [compareBusy, setCompareBusy] = useState(false);
  const [compareError, setCompareError] = useState<string | null>(null);
  const [compare, setCompare] = useState<unknown>(null);
  const [followBusy, setFollowBusy] = useState(false);
  const [followed, setFollowed] = useState(false);

  useEffect(() => {
    setCompareIds(id);
    setCompare(null);
    setCompareError(null);
    setSelectedTimeline(null);
    setFollowed(watches.some((watch) => toText(watch.targetType ?? watch.target_type) === "entity" && toText(watch.targetId ?? watch.target_id) === id));
  }, [id, watches]);

  const timelineEvents = useMemo(
    () =>
      (parsed?.events ?? []).map((event) => ({
        id: event.id,
        date: (event.firstPublishedAt ?? event.first_published_at ?? event.occurredAt ?? event.occurred_at ?? event.createdAt ?? new Date().toISOString()) as string,
        title: eventTitle(event),
        meta: `${fmtDateTime(event.firstPublishedAt ?? event.first_published_at ?? event.occurredAt)}`,
      })),
    [parsed],
  );

  const selectedEvent = parsed?.events.find((event) => event.id === selectedTimeline) ?? null;

  const compareColumns = useMemo(() => {
    const root = toRecord(compare);
    const columnsRaw = Array.isArray(root.columns) ? root.columns : [];
    return columnsRaw.map((column, index) => {
      if (typeof column === "string") return { id: column, name: column };
      const record = toRecord(column);
      const cid = toText(record.id ?? record.entityId ?? record.entity_id, `entity-${index}`);
      return { id: cid, name: toText(record.name ?? record.canonicalName ?? record.canonical_name ?? record.title, cid) };
    });
  }, [compare]);

  const compareRows = useMemo(() => {
    const root = toRecord(compare);
    return Array.isArray(root.rows) ? root.rows.map(toRecord) : [];
  }, [compare]);

  const follow = async () => {
    setFollowBusy(true);
    try {
      await post("/watches", { targetType: "entity", targetId: id, mode: "both", label: toText(parsed?.entity.canonicalName ?? parsed?.entity.name, id) });
      setFollowed(true);
      toast.success("已关注该实体，可在关注页调整接收方式");
      await refreshSession();
    } catch (err) {
      toast.error(toApiError(err).message || "关注失败");
    } finally {
      setFollowBusy(false);
    }
  };

  const runCompare = async (event: FormEvent) => {
    event.preventDefault();
    setCompareError(null);
    const ids = compareIds.split(/[\s,，]+/).map((item: string) => item.trim()).filter(Boolean);
    if (ids.length < 2 || ids.length > 4) {
      setCompareError("请输入 2–4 个实体 ID，用逗号分隔");
      return;
    }
    setCompareBusy(true);
    try {
      const response = await post<unknown>("/compare", { entityIds: Array.from(new Set(ids)), windowDays: 90 });
      setCompare(response.data);
    } catch (err) {
      const apiError: ApiError = toApiError(err);
      setCompareError(apiError.status === 422 ? apiError.message || "对比条件有误，请检查实体 ID。" : apiError.message || "对比暂时不可用。");
      setCompare(null);
    } finally {
      setCompareBusy(false);
    }
  };

  if (query.loading && !parsed) {
    return <PageStack><Link href="/entities" className="link inline-flex w-fit items-center gap-1.5 text-sm"><ArrowLeft className="size-3.5" aria-hidden="true" />返回实体</Link><LoadingState label="正在读取实体与时间线…" rows={5} /></PageStack>;
  }
  if (query.error && !parsed) {
    return <PageStack><Link href="/entities" className="link inline-flex w-fit items-center gap-1.5 text-sm"><ArrowLeft className="size-3.5" aria-hidden="true" />返回实体</Link><ErrorState error={query.error} onRetry={query.refresh} /></PageStack>;
  }
  if (!parsed) {
    return <EmptyState title="内容不可用或无权访问" description="请确认实体链接是否正确。" action={<Link href="/entities" className="link text-sm">返回实体</Link>} />;
  }

  const { entity, aliases, products, events, sources } = parsed;
  const name = toText(entity.canonicalName ?? entity.canonical_name ?? entity.name, "未命名实体");
  const roots = products.length > 0;
  const selectedInTimeline = timelineEvents.some((event) => event.id === (selectedTimeline ?? timelineEvents[0]?.id));

  return (
    <PageStack>
      <Link href="/entities" className="link inline-flex w-fit items-center gap-1.5 text-sm">
        <ArrowLeft className="size-3.5" aria-hidden="true" />
        返回实体
      </Link>
      <PageHeader
        eyebrow={<>实体 · {toText(entity.type, "未分类")}</>}
        title={name}
        description={toText(entity.description) || undefined}
        actions={
          <Button variant={followed ? "secondary" : "primary"} size="sm" className="h-9" onClick={() => void follow()} disabled={followBusy || followed}>
            {followed ? <CheckCircle2 className="size-3.5" aria-hidden="true" /> : <Plus className="size-3.5" aria-hidden="true" />}
            {followed ? "已关注" : followBusy ? "正在关注…" : "关注实体"}
          </Button>
        }
        meta={
          <>
            {optionalText(entity.domain) ? <span>官网 {toText(entity.domain)}</span> : null}
            <span>别名 {aliases.length}</span>
            <span>事件 {events.length}</span>
            <span>来源 {sources.length}</span>
            {optionalText(entity.scopeId ?? entity.scope_id) ? <span>范围 {toText(entity.scopeId ?? entity.scope_id)}</span> : null}
          </>
        }
      />

      {aliases.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs text-muted-foreground">别名与消歧：</span>
          {aliases.map((alias) => <span key={alias} className="chip">{alias}</span>)}
        </div>
      ) : null}

      <Card size="compact" className="gap-4">
        <CardHeader className="flex-row items-center gap-2 px-4 sm:px-5">
          <span className="grid size-8 place-items-center rounded-full bg-primary/10 text-[var(--primary)]"><Layers3 className="size-4" aria-hidden="true" /></span>
          <CardTitle as="h2" className="text-base font-semibold">产品树与关系</CardTitle>
        </CardHeader>
        <CardContent className="px-4 sm:px-5">
          {roots ? <ProductTree products={products} /> : <p className="rounded-xl border border-dashed border-border px-4 py-5 text-sm text-muted-foreground">暂无产品树或实体关系信息。</p>}
        </CardContent>
      </Card>

      <section className="space-y-3" aria-labelledby="entity-timeline">
        <SectionHeading id="entity-timeline" title="事件时间线" meta={`${events.length} 条`} />
        {events.length === 0 ? (
          <EmptyState title="暂无关联事件" description="当该实体出现在已入库事件中时，会按时间展示在这里。" />
        ) : (
          <Card size="compact" className="gap-3 overflow-hidden">
            <CardContent className="space-y-3 px-2 pt-1 sm:px-4">
              <div className="overflow-x-auto">
                <Timeline
                  events={timelineEvents}
                  value={selectedInTimeline ? selectedTimeline ?? timelineEvents[0]?.id : timelineEvents[0]?.id}
                  onValueChange={setSelectedTimeline}
                  height={230}
                  formatDate={(date) => `${date.getMonth() + 1}月${date.getDate()}日`}
                  formatYear={(date) => `${date.getFullYear()}`}
                  labels={{ label: "事件时间线", hint: "使用左右方向键切换事件" }}
                />
              </div>
              {selectedEvent ? (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-background/60 px-3.5 py-2.5">
                  <div className="flex min-w-0 items-center gap-2">
                    <VerificationBadge value={selectedEvent.verification} />
                    <span className="truncate text-sm font-medium text-foreground">{eventTitle(selectedEvent)}</span>
                  </div>
                  <Link href={`/events/${encodeURIComponent(selectedEvent.id)}`} className="link text-sm">打开事件详情</Link>
                </div>
              ) : null}
              <details className="rounded-xl border border-border px-3.5 py-2.5 text-sm">
                <summary className="cursor-pointer text-xs font-medium text-muted-foreground hover:text-foreground">按列表查看全部事件</summary>
                <ul className="mt-2.5 space-y-2">
                  {events.map((eventItem) => (
                    <li key={eventItem.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-border/60 pb-2 last:border-0 last:pb-0">
                      <Link href={`/events/${encodeURIComponent(eventItem.id)}`} className="min-w-0 flex-1 text-sm font-medium text-foreground hover:text-[var(--primary)]">{eventTitle(eventItem)}</Link>
                      <span className="num text-xs text-muted-foreground">{fmtDate(eventItem.firstPublishedAt ?? eventItem.occurredAt ?? eventItem.createdAt)}</span>
                    </li>
                  ))}
                </ul>
              </details>
            </CardContent>
          </Card>
        )}
      </section>

      <section className="space-y-3" aria-labelledby="entity-sources">
        <SectionHeading id="entity-sources" title="来源覆盖" meta={`${sources.length} 个`} />
        {sources.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border px-4 py-5 text-sm text-muted-foreground">暂无来源覆盖信息。</p>
        ) : (
          <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3">
            {sources.map((source, index) => (
              <Card key={toText(source.id, `source-${index}`)} size="compact" className="gap-1.5 py-3.5">
                <CardContent className="space-y-1 px-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-sm font-semibold text-foreground">{toText(source.name ?? source.publisher ?? source.title, "未命名来源")}</p>
                    {source.rights || source.contentLevel ? <span className="chip">{rightsLabel(source.rights ?? source.contentLevel)}</span> : null}
                  </div>
                  <p className="text-xs text-muted-foreground">{optionalText(source.lastOkAt ?? source.last_ok_at) ? `最近成功 ${fmtDateTime(source.lastOkAt ?? source.last_ok_at)}` : optionalText(source.url) ?? "来源详情以管理页为准"}</p>
                </CardContent>
              </Card>
            ))}
          </div>
        )}
      </section>

      <section className="space-y-3" aria-labelledby="entity-compare">
        <SectionHeading id="entity-compare" title="企业 / 实体对比" meta="2–4 个实体 · 同口径" />
        <Card size="compact" className="gap-3">
          <CardContent className="space-y-3 px-4 sm:px-5">
            <form onSubmit={runCompare} className="flex flex-col gap-2 sm:flex-row">
              <div className="min-w-0 flex-1">
                <Input value={compareIds} onChange={(value) => { setCompareIds(value); setCompareError(null); }} placeholder="输入 2–4 个实体 ID，逗号分隔" aria-label="对比实体 ID" />
              </div>
              <Button type="submit" disabled={compareBusy} className="shrink-0">
                <GitCompareArrows className="size-4" aria-hidden="true" />
                {compareBusy ? "正在对比…" : "开始对比"}
              </Button>
            </form>
            {compareError ? <InlineAlert variant="danger" title="无法完成对比">{compareError}</InlineAlert> : null}
            {compare && compareRows.length === 0 ? <p className="text-sm text-muted-foreground">本次窗口内没有可对比的同口径指标。</p> : null}
            {compareRows.length > 0 ? (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>指标</th>
                      {compareColumns.map((column) => <th key={column.id}>{column.name}</th>)}
                    </tr>
                  </thead>
                  <tbody>
                    {compareRows.map((row, rowIndex) => {
                      const cells = toRecord(row.cells);
                      return (
                        <tr key={`${toText(row.metric, String(rowIndex))}-${rowIndex}`}>
                          <td>
                            <span className="font-medium text-foreground">{toText(row.label ?? row.metric, "指标")}</span>
                            {row.comparable === false ? <span className="chip ml-1.5 text-[var(--warning)]">不可比</span> : null}
                          </td>
                          {compareColumns.map((column) => {
                            const cell = toRecord(cells[column.id]);
                            const missing = cell.missing === true || cell.value === null || cell.value === undefined || cell.value === "";
                            const comparable = cell.comparable !== false && row.comparable !== false;
                            const display = cell.display ?? cell.value;
                            const evidenceIds = Array.isArray(cell.evidenceIds) ? cell.evidenceIds : [];
                            return (
                              <td key={column.id}>
                                <span className={missing ? "text-muted-foreground" : "num text-foreground"}>{missing ? "未知" : toText(display, "—")}</span>
                                {!comparable ? <span className="chip ml-1.5 text-[var(--warning)]">不可比</span> : null}
                                {evidenceIds.length > 0 ? <p className="mt-1 text-[11px] text-muted-foreground">证据 {evidenceIds.length} 条</p> : null}
                                {optionalText(cell.note) ? <p className="mt-1 text-xs leading-5 text-muted-foreground">{toText(cell.note)}</p> : null}
                              </td>
                            );
                          })}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : null}
            <p className="text-xs leading-5 text-muted-foreground">缺失值显示为「未知」，不按零处理；币种、单位或统计口径不同的单元格标记为「不可比」。</p>
          </CardContent>
        </Card>
      </section>

      {events.length > 0 ? (
        <details className="rounded-2xl border border-border bg-card px-4 py-3 text-sm">
          <summary className="cursor-pointer text-xs text-muted-foreground">展开事件卡片</summary>
          <div className="mt-3 grid gap-3 lg:grid-cols-2">
            {events.slice(0, 4).map((eventItem) => <EventCard key={eventItem.id} event={eventItem} />)}
          </div>
        </details>
      ) : null}
    </PageStack>
  );
}
