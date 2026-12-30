"use client";

import { useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { BellRing, Eye, Layers3, Plus, Radio, Trash2 } from "lucide-react";
import { useSession } from "@/components/providers";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  toast,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { del, get, post, put, toApiError, withQuery } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import {
  listOf,
  optionalText,
  toRecord,
  toText,
  type AnyRecord,
} from "@/lib/normalize";

const TARGET_TYPES = [
  { value: "topic", label: "专题" },
  { value: "entity", label: "企业 / 实体" },
  { value: "source", label: "来源" },
  { value: "keyword", label: "关键词" },
  { value: "event", label: "事件" },
];
const TYPE_LABELS: Record<string, string> = Object.fromEntries(TARGET_TYPES.map((item) => [item.value, item.label]));
const MODE_OPTIONS = [
  { value: "feed", label: "出现在动态" },
  { value: "notify", label: "通知我" },
  { value: "both", label: "动态 + 通知" },
];
const MODE_LABELS: Record<string, string> = Object.fromEntries(MODE_OPTIONS.map((item) => [item.value, item.label]));

function sourceIdsOf(pack: AnyRecord): string[] {
  const raw = pack.sourceIds ?? pack.source_ids ?? pack.sources;
  if (!Array.isArray(raw)) return [];
  return raw
    .map((item) => (typeof item === "string" ? item : optionalText(toRecord(item).id) ?? optionalText(toRecord(item).sourceId)))
    .filter((value): value is string => Boolean(value));
}

function impactSummary(payload: unknown): { lines: string[]; events: AnyRecord[] } {
  const root = toRecord(payload);
  const lines: string[] = [];
  for (const key of ["summary", "message", "impact", "note"]) {
    if (optionalText(root[key])) lines.push(toText(root[key]));
  }
  for (const key of ["matchedCount", "matched", "eventCount", "ruleCount", "total"]) {
    if (typeof root[key] === "number") lines.push(`${key === "eventCount" ? "关联事件" : key === "ruleCount" ? "受影响规则" : "命中数量"}：${root[key]}`);
  }
  if (typeof root.sourceCount === "number") {
    lines.unshift(`分组来源 ${root.sourceCount} 个${typeof root.accessibleSourceCount === "number" ? `（当前可访问 ${root.accessibleSourceCount} 个）` : ""}`);
  }
  if (typeof root.postCount === "number") lines.push(`关联原始资讯 ${root.postCount} 条`);
  if (root.empty === true) lines.push("分组当前为空，不会回退到全部来源。");
  else if (root.matchesAll === false && root.sourceCount) lines.push("仅匹配分组内列出的来源。");
  const directEvents = listOf(root.events ?? root.items ?? root.matchedEvents ?? {});
  const sourceEntries = Array.isArray(root.sources) ? root.sources.map(toRecord) : [];
  const events = directEvents.length
    ? directEvents
    : sourceEntries.map((source) => ({
        id: source.id,
        title: source.name ?? source.title,
        state: source.state,
      }));
  return { lines, events };
}

export default function WatchPage() {
  const { scopeId, refresh: refreshSession } = useSession();
  const watchesQuery = useApi<unknown>("/watches");
  const packsQuery = useApi<unknown>(withQuery("/packs", { scopeId: scopeId || undefined, limit: 50 }));

  const [showWatchForm, setShowWatchForm] = useState(false);
  const [targetType, setTargetType] = useState("topic");
  const [targetId, setTargetId] = useState("");
  const [label, setLabel] = useState("");
  const [mode, setMode] = useState("both");
  const [watchError, setWatchError] = useState<string | null>(null);
  const [watchBusy, setWatchBusy] = useState(false);
  const [rowBusy, setRowBusy] = useState<string | null>(null);

  const [showPackForm, setShowPackForm] = useState(false);
  const [packName, setPackName] = useState("");
  const [packDescription, setPackDescription] = useState("");
  const [packSources, setPackSources] = useState("");
  const [packError, setPackError] = useState<string | null>(null);
  const [packBusy, setPackBusy] = useState(false);
  const [memberDrafts, setMemberDrafts] = useState<Record<string, string>>({});
  const [impactById, setImpactById] = useState<Record<string, { loading?: boolean; error?: string; lines?: string[]; events?: AnyRecord[] }>>({});

  const watches = useMemo(() => listOf(watchesQuery.data), [watchesQuery.data]);
  const packs = useMemo(() => listOf(packsQuery.data), [packsQuery.data]);

  const grouped = useMemo(() => {
    const map = new Map<string, AnyRecord[]>();
    for (const watch of watches) {
      const type = toText(watch.targetType ?? watch.target_type, "other");
      map.set(type, [...(map.get(type) ?? []), watch]);
    }
    return Array.from(map.entries());
  }, [watches]);

  const reload = async () => {
    watchesQuery.refresh();
    packsQuery.refresh();
    await refreshSession();
  };

  const addWatch = async (event: FormEvent) => {
    event.preventDefault();
    setWatchError(null);
    if (!targetId.trim()) {
      setWatchError(targetType === "keyword" ? "请输入关注关键词" : "请输入对象 ID");
      return;
    }
    setWatchBusy(true);
    try {
      await post("/watches", {
        targetType,
        targetId: targetId.trim(),
        mode,
        label: label.trim() || undefined,
      });
      toast.success("关注已保存");
      setTargetId("");
      setLabel("");
      setShowWatchForm(false);
      await reload();
    } catch (err) {
      setWatchError(toApiError(err).message || "保存关注失败。");
    } finally {
      setWatchBusy(false);
    }
  };

  const removeWatch = async (watch: AnyRecord) => {
    const id = toText(watch.id);
    if (!id) return;
    setRowBusy(id);
    try {
      await del(`/watches/${encodeURIComponent(id)}`);
      toast.success("已取消关注");
      await reload();
    } catch (err) {
      toast.error(toApiError(err).message || "取消关注失败");
    } finally {
      setRowBusy(null);
    }
  };

  const changeMode = async (watch: AnyRecord, nextMode: string) => {
    const id = toText(watch.id);
    const type = toText(watch.targetType ?? watch.target_type);
    const objectId = toText(watch.targetId ?? watch.target_id);
    if (!type || !objectId) return;
    setRowBusy(id);
    try {
      await post("/watches", {
        targetType: type,
        targetId: objectId,
        mode: nextMode,
        label: optionalText(watch.label ?? watch.title),
      });
      toast.success(`已改为「${MODE_LABELS[nextMode]}」`);
      await reload();
    } catch (err) {
      toast.error(toApiError(err).message || "更新关注方式失败");
    } finally {
      setRowBusy(null);
    }
  };

  const createPack = async (event: FormEvent) => {
    event.preventDefault();
    setPackError(null);
    if (!packName.trim()) {
      setPackError("请填写来源分组名称");
      return;
    }
    setPackBusy(true);
    try {
      const sourceIds = packSources.split(/[\s,，]+/).map((item) => item.trim()).filter(Boolean);
      await post("/packs", {
        name: packName.trim(),
        description: packDescription.trim() || undefined,
        sourceIds,
        ...(scopeId ? { scopeId } : {}),
      });
      toast.success("来源分组已创建");
      setPackName("");
      setPackDescription("");
      setPackSources("");
      setShowPackForm(false);
      await reload();
    } catch (err) {
      setPackError(toApiError(err).message || "创建来源分组失败。");
    } finally {
      setPackBusy(false);
    }
  };

  const saveMembers = async (pack: AnyRecord) => {
    const id = toText(pack.id);
    if (!id) return;
    const draft = memberDrafts[id] ?? sourceIdsOf(pack).join(", ");
    const sourceIds = draft.split(/[\s,，]+/).map((item) => item.trim()).filter(Boolean);
    setPackBusy(true);
    try {
      await put(`/packs/${encodeURIComponent(id)}/members`, { sourceIds });
      toast.success("分组成员已更新");
      await packsQuery.refresh();
    } catch (err) {
      toast.error(toApiError(err).message || "更新分组成员失败");
    } finally {
      setPackBusy(false);
    }
  };

  const loadImpact = async (pack: AnyRecord) => {
    const id = toText(pack.id);
    if (!id) return;
    setImpactById((current) => ({ ...current, [id]: { loading: true } }));
    try {
      const response = await get<unknown>(`/packs/${encodeURIComponent(id)}/impact`);
      const summary = impactSummary(response.data);
      setImpactById((current) => ({
        ...current,
        [id]: { loading: false, lines: summary.lines, events: summary.events },
      }));
    } catch (err) {
      setImpactById((current) => ({
        ...current,
        [id]: { loading: false, error: toApiError(err).message || "影响预览暂时不可用" },
      }));
    }
  };

  const busy = watchBusy || packBusy || Boolean(rowBusy);

  return (
    <PageStack>
      <PageHeader
        eyebrow="订阅"
        title="关注"
        description="区分「出现在动态」与「通知我」：关注只决定你看到什么和收到什么提醒，不会扩大内容访问范围。"
        actions={
          <Button size="sm" className="h-9" onClick={() => setShowWatchForm((value) => !value)}>
            <Plus className="size-3.5" aria-hidden="true" />
            新增关注
          </Button>
        }
      />

      {showWatchForm ? (
        <Card size="compact" className="gap-4">
          <CardHeader className="px-4">
            <CardTitle as="h2" className="text-base font-semibold">新增关注</CardTitle>
            <CardDescription>按专题、实体、来源、关键词或事件关注。</CardDescription>
          </CardHeader>
          <CardContent className="px-4">
            <form onSubmit={addWatch} className="space-y-3">
              {watchError ? <InlineAlert variant="danger" title="关注未保存">{watchError}</InlineAlert> : null}
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <FieldSelect label="对象类型" value={targetType} onValueChange={setTargetType} options={TARGET_TYPES} disabled={busy} />
                <FormField label={targetType === "keyword" ? "关键词" : "对象 ID"} htmlFor="watch-target" required>
                  <Input id="watch-target" value={targetId} onChange={setTargetId} placeholder={targetType === "keyword" ? "例如：具身智能" : "填写对象 ID"} disabled={busy} />
                </FormField>
                <FormField label="显示名称（可选）" htmlFor="watch-label">
                  <Input id="watch-label" value={label} onChange={setLabel} placeholder="便于自己识别" disabled={busy} />
                </FormField>
                <FieldSelect label="接收方式" value={mode} onValueChange={setMode} options={MODE_OPTIONS} disabled={busy} />
              </div>
              <div className="flex flex-wrap justify-end gap-2">
                <Button variant="secondary" size="sm" type="button" onClick={() => setShowWatchForm(false)} disabled={busy}>取消</Button>
                <Button type="submit" size="sm" disabled={busy}>{watchBusy ? "正在保存…" : "保存关注"}</Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      <section className="space-y-3" aria-labelledby="watch-list-heading">
        <SectionHeading
          id="watch-list-heading"
          title="我的关注"
          meta={`${watches.length} 项`}
          action={
            <Button variant="ghost" size="sm" onClick={() => watchesQuery.refresh()} disabled={watchesQuery.loading}>
              {watchesQuery.loading ? "刷新中…" : "刷新"}
            </Button>
          }
        />
        {watchesQuery.loading && !watchesQuery.data ? (
          <LoadingState label="正在读取关注列表…" rows={3} />
        ) : watchesQuery.error && !watchesQuery.data ? (
          <ErrorState error={watchesQuery.error} onRetry={watchesQuery.refresh} />
        ) : watches.length === 0 ? (
          <EmptyState
            icon={Eye}
            title="还没有关注对象"
            description="关注专题、企业或关键词后，新变化可以进入动态，或按你选择的方式提醒你。"
            action={<Button size="sm" onClick={() => setShowWatchForm(true)}>新增关注</Button>}
          />
        ) : (
          grouped.map(([type, list]) => (
            <div key={type} className="space-y-2">
              <h3 className="text-xs font-semibold tracking-wide text-muted-foreground">
                {TYPE_LABELS[type] ?? type} · {list.length}
              </h3>
              <div className="grid gap-2.5 lg:grid-cols-2">
                {list.map((watch, index) => {
                  const id = toText(watch.id, `${type}-${index}`);
                  const currentMode = toText(watch.mode ?? watch.notify_mode, "feed");
                  const name = toText(watch.label ?? watch.title ?? watch.targetTitle ?? watch.targetId ?? watch.target_id, "未命名关注");
                  const objectId = toText(watch.targetId ?? watch.target_id);
                  const isBusy = rowBusy === id;
                  return (
                    <Card key={id} size="compact" className="gap-2.5 py-3.5">
                      <CardContent className="flex items-start justify-between gap-3 px-4">
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <p className="text-sm font-semibold text-foreground">{name}</p>
                            <StatusBadge
                              tone={currentMode === "feed" ? "info" : currentMode === "notify" ? "warning" : "success"}
                              label={MODE_LABELS[currentMode] ?? currentMode}
                              showIcon={false}
                            />
                          </div>
                          <p className="mt-1 truncate text-xs text-muted-foreground">
                            {TYPE_LABELS[type] ?? type} · {objectId || "—"}
                          </p>
                          <div className="relative z-10 mt-2.5 flex flex-wrap items-center gap-1.5">
                            <div className="w-[138px]">
                              <FieldSelect
                                value={currentMode}
                                onValueChange={(next) => void changeMode(watch, next)}
                                options={MODE_OPTIONS.filter((item) => item.value !== currentMode)}
                                ariaLabel="修改接收方式"
                                disabled={isBusy || busy}
                                className="[&_button]:h-8 [&_button]:rounded-full [&_button]:px-3 [&_button]:text-xs"
                              />
                            </div>
                            {objectId && (type === "topic" || type === "entity" || type === "event") ? (
                              <Link
                                href={type === "topic" ? `/topics/${encodeURIComponent(objectId)}` : type === "entity" ? `/entities/${encodeURIComponent(objectId)}` : `/events/${encodeURIComponent(objectId)}`}
                                className="link px-1 text-xs"
                              >
                                查看对象
                              </Link>
                            ) : null}
                          </div>
                        </div>
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={`取消关注 ${name}`}
                          title="取消关注"
                          disabled={isBusy || busy}
                          onClick={() => void removeWatch(watch)}
                          className="text-muted-foreground hover:text-destructive"
                        >
                          <Trash2 className="size-4" aria-hidden="true" />
                        </Button>
                      </CardContent>
                    </Card>
                  );
                })}
              </div>
            </div>
          ))
        )}
      </section>

      <section className="space-y-3" aria-labelledby="packs-heading">
        <SectionHeading
          id="packs-heading"
          title="来源分组"
          meta={`${packs.length} 个分组`}
          action={
            <Button variant="secondary" size="sm" onClick={() => setShowPackForm((value) => !value)}>
              <Plus className="size-3.5" aria-hidden="true" />
              新建分组
            </Button>
          }
        />
        <p className="text-xs leading-5 text-muted-foreground">
          来源分组只用于组织采集来源，不会改变访问权限。把某个分组设为关注后，可在关注列表中切换「动态」或「通知我」。
        </p>

        {showPackForm ? (
          <Card size="compact" className="gap-3">
            <CardHeader className="px-4">
              <CardTitle as="h3" className="text-sm font-semibold">新建来源分组</CardTitle>
            </CardHeader>
            <CardContent className="px-4">
              <form onSubmit={createPack} className="space-y-3">
                {packError ? <InlineAlert variant="danger" title="分组未创建">{packError}</InlineAlert> : null}
                <div className="grid gap-3 sm:grid-cols-2">
                  <FormField label="分组名称" htmlFor="pack-name" required>
                    <Input id="pack-name" value={packName} onChange={setPackName} placeholder="例如：官方模型博客" disabled={packBusy} />
                  </FormField>
                  <FormField label="说明（可选）" htmlFor="pack-description">
                    <Input id="pack-description" value={packDescription} onChange={setPackDescription} placeholder="这组来源覆盖什么" disabled={packBusy} />
                  </FormField>
                </div>
                <FormField label="来源 ID（可选，逗号分隔）" htmlFor="pack-sources" hint="可稍后在分组卡片中调整成员">
                  <Textarea id="pack-sources" rows={2} value={packSources} onChange={(event) => setPackSources(event.target.value)} placeholder="src_xxx, src_yyy" disabled={packBusy} />
                </FormField>
                <div className="flex flex-wrap justify-end gap-2">
                  <Button variant="secondary" size="sm" type="button" onClick={() => setShowPackForm(false)} disabled={packBusy}>取消</Button>
                  <Button type="submit" size="sm" disabled={packBusy}>{packBusy ? "正在创建…" : "创建分组"}</Button>
                </div>
              </form>
            </CardContent>
          </Card>
        ) : null}

        {packsQuery.loading && !packsQuery.data ? (
          <LoadingState label="正在读取来源分组…" rows={3} />
        ) : packsQuery.error && !packsQuery.data ? (
          <ErrorState error={packsQuery.error} onRetry={packsQuery.refresh} />
        ) : packs.length === 0 ? (
          <EmptyState
            icon={Layers3}
            title="当前范围还没有来源分组"
            description="可以新建一个分组来组织来源，稍后再向分组添加成员。"
            action={<Button size="sm" onClick={() => setShowPackForm(true)}>新建分组</Button>}
          />
        ) : (
          <div className="grid gap-3 lg:grid-cols-2">
            {packs.map((pack, index) => {
              const id = toText(pack.id, `pack-${index}`);
              const members = sourceIdsOf(pack);
              const draft = memberDrafts[id] ?? members.join(", ");
              const impact = impactById[id];
              const sourcesList = Array.isArray(pack.sources) ? pack.sources.map(toRecord) : [];
              return (
                <Card key={id} size="compact" className="gap-3 py-4">
                  <CardHeader className="px-4">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <CardTitle as="h3" className="text-[15px] font-semibold">{toText(pack.name ?? pack.title, "未命名分组")}</CardTitle>
                        <CardDescription className="mt-0.5">{toText(pack.description) || "暂无说明"}</CardDescription>
                      </div>
                      <span className="chip num">{toText(pack.sourceCount ?? pack.source_count ?? members.length, "0")} 个来源</span>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-2.5 px-4">
                    {sourcesList.length > 0 ? (
                      <div className="flex flex-wrap gap-1.5">
                        {sourcesList.slice(0, 8).map((source, sourceIndex) => (
                          <span key={toText(source.id, String(sourceIndex))} className="chip">
                            {toText(source.name ?? source.title ?? source.id, "来源")}
                          </span>
                        ))}
                      </div>
                    ) : null}
                    <FormField label="分组成员来源 ID（逗号分隔）" htmlFor={`pack-members-${id}`}>
                      <Input
                        id={`pack-members-${id}`}
                        value={draft}
                        onChange={(value) => setMemberDrafts((current) => ({ ...current, [id]: value }))}
                        placeholder="src_xxx, src_yyy"
                        disabled={packBusy}
                      />
                    </FormField>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button variant="secondary" size="sm" onClick={() => void saveMembers(pack)} disabled={packBusy}>保存成员</Button>
                      <Button variant="ghost" size="sm" onClick={() => void loadImpact(pack)} disabled={impact?.loading}>
                        {impact?.loading ? "正在计算…" : "查看分组影响"}
                      </Button>
                    </div>
                    {impact?.error ? <p className="text-xs text-destructive">{impact.error}</p> : null}
                    {impact && !impact.loading && !impact.error ? (
                      <div className="rounded-xl border border-border bg-background/60 px-3 py-2.5 text-xs leading-5 text-muted-foreground">
                        {(impact.lines ?? []).map((line, lineIndex) => (
                          <p key={lineIndex}>{line}</p>
                        ))}
                        {impact.events && impact.events.length > 0 ? (
                          <ul className="mt-1.5 space-y-1">
                            {impact.events.slice(0, 5).map((event, eventIndex) => (
                              <li key={toText(event.id, String(eventIndex))} className="text-foreground/85">
                                · {toText(event.title ?? event.headline ?? event.name, "关联对象")}
                              </li>
                            ))}
                          </ul>
                        ) : null}
                        {(impact.lines?.length ?? 0) === 0 && (impact.events?.length ?? 0) === 0 ? (
                          <p>当前分组没有命中任何事件或规则。</p>
                        ) : null}
                      </div>
                    ) : null}
                  </CardContent>
                </Card>
              );
            })}
          </div>
        )}
      </section>

      <div className="flex items-center gap-2 rounded-2xl border border-border bg-card px-4 py-3 text-xs text-muted-foreground">
        <Radio className="size-3.5 shrink-0" aria-hidden="true" />
        动态与通知相互独立：关闭通知后，内容仍会按你的关注出现在动态中。
        <BellRing className="ml-auto size-3.5 shrink-0" aria-hidden="true" />
      </div>
    </PageStack>
  );
}
