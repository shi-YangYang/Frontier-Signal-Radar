"use client";

import { useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { BellRing, Copy, Pencil, Play, Plus, Power, RefreshCw, Save, Trash2 } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, CardHeader, CardTitle, Switch, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { fieldError, patch, post, toApiError, withQuery, type ApiError } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { CHANNEL_KIND_LABELS, channelKindLabel } from "@/lib/labels";
import { listOf, optionalNumber, optionalText, textList, toRecord, toText, type AnyRecord } from "@/lib/normalize";

const FIELD_OPTIONS = [
  { value: "keyword", label: "关键词 / 全文" },
  { value: "score", label: "重要性评分" },
  { value: "verification", label: "核验状态" },
  { value: "action", label: "动作类型" },
  { value: "entityId", label: "实体 ID" },
  { value: "topicId", label: "专题 ID" },
  { value: "sourceId", label: "来源 ID" },
  { value: "packId", label: "来源分组 ID" },
  { value: "lang", label: "语言" },
];
const OP_OPTIONS = [
  { value: "contains", label: "包含" },
  { value: "eq", label: "等于" },
  { value: "in", label: "属于任一（逗号分隔）" },
  { value: "gte", label: "大于等于" },
  { value: "lte", label: "小于等于" },
];
const MATCH_OPTIONS = [
  { value: "all", label: "满足全部条件（任一/全部）" },
  { value: "any", label: "满足任一条件" },
];
const MODE_OPTIONS = [
  { value: "event", label: "事件模式" },
  { value: "post", label: "原始资讯模式" },
];
const TZ_OPTIONS = [
  { value: "Asia/Shanghai", label: "Asia/Shanghai（UTC+8）" },
  { value: "UTC", label: "UTC" },
  { value: "Asia/Tokyo", label: "Asia/Tokyo（UTC+9）" },
  { value: "Europe/London", label: "Europe/London" },
  { value: "America/New_York", label: "America/New_York" },
];
const CHANNEL_OPTIONS = Object.entries(CHANNEL_KIND_LABELS)
  .filter(([kind]) => ["in_app", "feishu", "wecom", "dingtalk", "bark", "webhook", "email"].includes(kind))
  .map(([value, label]) => ({ value, label }));
const REASON_LABELS: Record<string, string> = {
  content_suppressed: "内容被抑制或撤回",
  daily_limit: "超出每日限额",
  alreadySent: "已发送过",
  quiet: "静默时段延后",
};
const FIELD_LABELS: Record<string, string> = Object.fromEntries(FIELD_OPTIONS.map((item) => [item.value, item.label]));

type ConditionDraft = { field: string; op: string; value: string };
type PreviewData = {
  matched: number; immediate: number; deferred: number; suppressed: number; sent: number;
  reasons: AnyRecord; samples: AnyRecord[]; evaluatedEvents?: number; evaluated_events?: number;
};

function numberOr(value: unknown): number {
  return optionalNumber(value) ?? 0;
}

function parsePreview(payload: unknown): PreviewData {
  const root = toRecord(payload);
  return {
    matched: numberOr(root.matched),
    immediate: numberOr(root.immediate),
    deferred: numberOr(root.deferred),
    suppressed: numberOr(root.suppressed),
    sent: numberOr(root.sent),
    reasons: toRecord(root.reasons),
    samples: listOf(root.samples),
    evaluatedEvents: optionalNumber(root.evaluatedEvents ?? root.evaluated_events) ?? undefined,
  };
}

function parsePredicateDraft(predicateRaw: unknown): { mode: "all" | "any"; conditions: ConditionDraft[]; exclude: string[]; nested: boolean } | null {
  const predicate = toRecord(predicateRaw);
  const mode = Array.isArray(predicate.all) ? "all" : Array.isArray(predicate.any) ? "any" : null;
  if (!mode) return null;
  const items = Array.isArray(predicate[mode]) ? (predicate[mode] as unknown[]) : [];
  const conditions: ConditionDraft[] = [];
  let nested = false;
  for (const entry of items) {
    const record = toRecord(entry);
    if (optionalText(record.field)) {
      const value = record.value;
      conditions.push({ field: toText(record.field), op: toText(record.op, "contains"), value: Array.isArray(value) ? value.join(", ") : toText(value) });
    } else {
      nested = true;
    }
  }
  const excludeItems = Array.isArray(predicate.exclude) ? predicate.exclude : [];
  const exclude: string[] = [];
  for (const entry of excludeItems) {
    const record = toRecord(entry);
    if (toText(record.field) === "keyword" && ["contains", "eq"].includes(toText(record.op))) exclude.push(toText(record.value));
    else nested = true;
  }
  return { mode, conditions, exclude, nested };
}

function buildPredicate(matchMode: string, conditions: ConditionDraft[], excludeText: string): { predicate?: AnyRecord; error?: string } {
  if (conditions.length === 0) return { error: "至少需要一条条件" };
  const built: AnyRecord[] = [];
  for (let index = 0; index < conditions.length; index += 1) {
    const condition = conditions[index];
    const raw = condition.value.trim();
    if (!raw) return { error: `第 ${index + 1} 条条件缺少比较值` };
    let value: unknown = raw;
    if (condition.op === "in") {
      value = raw.split(/[,，]/).map((item) => item.trim()).filter(Boolean);
      if ((value as string[]).length === 0) return { error: `第 ${index + 1} 条条件的取值列表为空` };
    } else if (condition.op === "gte" || condition.op === "lte") {
      const numeric = Number(raw);
      if (!Number.isFinite(numeric)) return { error: `第 ${index + 1} 条条件的比较值必须是数字` };
      value = numeric;
    }
    built.push({ field: condition.field, op: condition.op, value });
  }
  const predicate: AnyRecord = { [matchMode]: built };
  const excludes = excludeText.split(/[\n,，]+/).map((item) => item.trim()).filter(Boolean).map((keyword) => ({ field: "keyword", op: "contains", value: keyword }));
  if (excludes.length > 0) predicate.exclude = excludes;
  return { predicate };
}

function createEmptyForm(scopeId: string) {
  return {
    name: "", scopeId, mode: "event", matchMode: "all",
    conditions: [{ field: "keyword", op: "contains", value: "" }] as ConditionDraft[],
    excludeKeywords: "", channelKind: "in_app", channelId: "", timezone: "Asia/Shanghai",
    quietEnabled: true, quietFrom: "22:00", quietTo: "08:00", dailyLimit: "10",
  };
}

export default function RulesPage() {
  const { scopeId: sessionScopeId, scopes } = useSession();
  const initialScope = sessionScopeId || scopes[0]?.id || "";
  const listQuery = useApi<unknown>(withQuery("/rules", { scopeId: sessionScopeId || undefined, limit: 50 }));
  const rules = useMemo(() => listOf(listQuery.data), [listQuery.data]);
  const channelsQuery = useApi<unknown>("/channels");
  const channelsRoot = useMemo(() => toRecord(channelsQuery.data), [channelsQuery.data]);
  const availableChannels = useMemo(() => listOf(channelsRoot), [channelsRoot]);
  const externalDeliveryReady = Boolean(channelsRoot.externalDeliveryEnabled);
  const [form, setForm] = useState(() => createEmptyForm(initialScope));
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingVersion, setEditingVersion] = useState<number | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [formError, setFormError] = useState<ApiError | string | null>(null);
  const [saving, setSaving] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [preview, setPreview] = useState<PreviewData | null>(null);
  const [previewLabel, setPreviewLabel] = useState("");
  const [previewError, setPreviewError] = useState<ApiError | null>(null);
  const [rowBusy, setRowBusy] = useState<string | null>(null);
  const [formVersion, setFormVersion] = useState(0);

  const updateForm = (patchValue: Partial<typeof form>) => {
    setForm((current) => ({ ...current, ...patchValue }));
    setFormError(null);
  };
  const updateCondition = (index: number, next: Partial<ConditionDraft>) => {
    updateForm({ conditions: form.conditions.map((item, i) => (i === index ? { ...item, ...next } : item)) });
  };
  const scopeOptions = scopes.map((scope) => ({ value: scope.id, label: scope.name }));
  const effectiveScope = form.scopeId || initialScope;
  const channelsForKind = useMemo(() => {
    const matching = availableChannels.filter((channel) => toText(channel.kind) === form.channelKind);
    const options = matching.map((channel) => ({
      value: toText(channel.id),
      label: `${toText(channel.name, "未命名渠道")}（${toText(channel.scopeId ?? channel.scope_id, "—")}）`,
    }));
    const selected = form.channelId.trim();
    if (!selected || options.some((option) => option.value === selected)) return options;
    return [{ value: selected, label: `当前渠道 ${selected}（可能已停用或不再可用）` }, ...options];
  }, [availableChannels, form.channelId, form.channelKind]);
  const channelOptions = useMemo(
    () =>
      form.channelKind === "in_app"
        ? [{ value: "", label: "默认：按规则范围自动选择站内渠道" }, ...channelsForKind]
        : channelsForKind.length > 0
          ? [{ value: "", label: `请选择${channelKindLabel(form.channelKind)}渠道` }, ...channelsForKind]
          : [{ value: "", label: "暂无可用渠道" }],
    [channelsForKind, form.channelKind],
  );
  const channelHint =
    form.channelKind === "in_app"
      ? "留空时由后端按规则范围选择已有站内渠道；没有时会自动创建。"
      : channelsQuery.loading && !channelsQuery.data
        ? "正在读取可用渠道…"
        : channelsQuery.error && !channelsQuery.data
          ? "渠道列表读取失败，请刷新页面或联系管理员。"
          : !externalDeliveryReady
            ? "外部投递总开关未开启，当前无法保存外部渠道规则。"
            : channelsForKind.length === 0
              ? "暂无已审批并启用的该类渠道，请联系管理员在系统设置中审批并启用。"
              : "仅显示已审批、已启用且你有权访问的渠道。";

  const composeRulePayload = () => {
    const result = buildPredicate(form.matchMode, form.conditions, form.excludeKeywords);
    if (result.error || !result.predicate) return { error: result.error ?? "条件有误" };
    if (!form.name.trim()) return { error: "请填写规则名称" };
    if (!effectiveScope) return { error: "请选择规则所属范围" };
    const limitValue = Number(form.dailyLimit);
    if (!Number.isInteger(limitValue) || limitValue < 0 || limitValue > 1000) return { error: "每日限额需为 0–1000 的整数" };
    if (!/^\d{2}:\d{2}$/.test(form.quietFrom) || !/^\d{2}:\d{2}$/.test(form.quietTo)) return { error: "静默时段格式应为 HH:MM" };
    if (form.channelKind !== "in_app" && !form.channelId.trim()) return { error: "请选择已审批并启用的外部渠道" };
    const destination = { kind: form.channelKind, ...(form.channelId.trim() ? { channelId: form.channelId.trim() } : {}) };
    return {
      payload: {
        name: form.name.trim(),
        scopeId: effectiveScope,
        mode: form.mode,
        predicate: result.predicate,
        destinations: [destination],
        timezone: form.timezone,
        quiet: form.quietEnabled ? { from: form.quietFrom, to: form.quietTo } : {},
        dailyLimit: limitValue,
      },
    };
  };

  const openCreate = () => {
    if (typeof channelsQuery.refresh === "function") channelsQuery.refresh();
    setForm(createEmptyForm(initialScope));
    setEditingId(null);
    setEditingVersion(null);
    setFormError(null);
    setPreview(null);
    setPreviewError(null);
    setFormVersion((value) => value + 1);
    setFormOpen(true);
  };

  const startEdit = (rule: AnyRecord) => {
    const parsed = parsePredicateDraft(rule.predicate);
    if (!parsed || parsed.nested) {
      setPreview(null);
      setPreviewError(null);
      toast.error("该规则包含嵌套条件，暂不支持在简化表单中编辑；可复制后新建。");
      return;
    }
    const quiet = toRecord(rule.quiet);
    setForm({
      name: toText(rule.name),
      scopeId: toText(rule.scopeId ?? rule.scope_id, initialScope),
      mode: toText(rule.mode, "event") === "post" ? "post" : "event",
      matchMode: parsed.mode,
      conditions: parsed.conditions.length ? parsed.conditions : [{ field: "keyword", op: "contains", value: "" }],
      excludeKeywords: parsed.exclude.join(", "),
      channelKind: toText(rule.channelKind ?? rule.channel_kind ?? (Array.isArray(rule.destinations) ? toRecord(rule.destinations[0]).kind : ""), "in_app") || "in_app",
      channelId: toText(Array.isArray(rule.destinations) ? toRecord(rule.destinations[0]).channelId ?? toRecord(rule.destinations[0]).channel_id : ""),
      timezone: toText(rule.timezone, "Asia/Shanghai"),
      quietEnabled: Boolean(optionalText(quiet.from) || optionalText(quiet.to)),
      quietFrom: toText(quiet.from, "22:00"),
      quietTo: toText(quiet.to, "08:00"),
      dailyLimit: toText(rule.dailyLimit ?? rule.daily_limit, "10"),
    });
    setEditingId(toText(rule.id));
    setEditingVersion(optionalNumber(rule.version));
    setFormError(null);
    setPreview(null);
    setPreviewError(null);
    setFormVersion((value) => value + 1);
    setFormOpen(true);
    if (typeof document !== "undefined") document.getElementById("rule-form")?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const previewCurrent = async () => {
    setPreviewError(null);
    const composed = composeRulePayload();
    if (composed.error || !composed.payload) {
      setFormError(composed.error ?? "条件有误");
      return;
    }
    setPreviewing(true);
    try {
      const response = await post<unknown>("/rules/preview", {
        predicate: composed.payload.predicate,
        scopeId: composed.payload.scopeId,
        timezone: composed.payload.timezone,
        quiet: composed.payload.quiet,
        dailyLimit: composed.payload.dailyLimit,
        lookbackDays: 7,
      });
      setPreview(parsePreview(response.data));
      setPreviewLabel(`${composed.payload.name || "未命名规则"} · 近 7 天`);
    } catch (err) {
      setPreviewError(toApiError(err));
    } finally {
      setPreviewing(false);
    }
  };

  const previewSaved = async (rule: AnyRecord) => {
    const id = toText(rule.id);
    if (!id) return;
    setPreviewError(null);
    setPreviewing(true);
    try {
      const response = await post<unknown>("/rules/preview", { ruleId: id, lookbackDays: 7 });
      setPreview(parsePreview(response.data));
      setPreviewLabel(`${toText(rule.name, "未命名规则")} · 近 7 天`);
    } catch (err) {
      setPreviewError(toApiError(err));
    } finally {
      setPreviewing(false);
    }
  };

  const saveRule = async (event: FormEvent) => {
    event.preventDefault();
    setFormError(null);
    const composed = composeRulePayload();
    if (composed.error || !composed.payload) {
      setFormError(composed.error ?? "请检查表单");
      return;
    }
    setSaving(true);
    try {
      if (editingId) {
        await patch(`/rules/${encodeURIComponent(editingId)}`, {
          ...composed.payload,
          ...(editingVersion !== null ? { expectedVersion: editingVersion } : {}),
        });
        toast.success("规则已保存为新版本，仅对生效后的新变化执行");
      } else {
        await post("/rules", { ...composed.payload, enabled: false });
        toast.success("规则草稿已保存");
      }
      setEditingId(null);
      setEditingVersion(null);
      setFormOpen(false);
      setPreview(null);
      listQuery.refresh();
    } catch (err) {
      setFormError(toApiError(err));
    } finally {
      setSaving(false);
    }
  };

  const setRuleStatus = async (rule: AnyRecord, status: "enabled" | "paused" | "archived") => {
    const id = toText(rule.id);
    if (!id) return;
    setRowBusy(id);
    try {
      const version = optionalNumber(rule.version);
      await patch(`/rules/${encodeURIComponent(id)}`, { status, ...(version !== null ? { expectedVersion: version } : {}) });
      toast.success(status === "enabled" ? "规则已启用" : status === "paused" ? "规则已暂停" : "规则已归档");
      listQuery.refresh();
    } catch (err) {
      toast.error(toApiError(err).message || "更新规则状态失败");
    } finally {
      setRowBusy(null);
    }
  };

  const duplicateRule = async (rule: AnyRecord) => {
    const id = toText(rule.id);
    setRowBusy(id);
    try {
      await post("/rules", {
        name: `${toText(rule.name, "未命名规则")} 副本`,
        scopeId: toText(rule.scopeId ?? rule.scope_id, initialScope),
        mode: toText(rule.mode, "event"),
        predicate: rule.predicate,
        destinations: Array.isArray(rule.destinations) ? rule.destinations : [{ kind: "in_app" }],
        timezone: toText(rule.timezone, "Asia/Shanghai"),
        quiet: toRecord(rule.quiet),
        dailyLimit: optionalNumber(rule.dailyLimit ?? rule.daily_limit) ?? 10,
        enabled: false,
      });
      toast.success("已复制为草稿");
      listQuery.refresh();
    } catch (err) {
      toast.error(toApiError(err).message || "复制规则失败");
    } finally {
      setRowBusy(null);
    }
  };

  const apiFieldMessage = formError && typeof formError !== "string" ? fieldError(formError, "name", "predicate", "scopeId", "destinations", "timezone", "quiet", "dailyLimit") : undefined;

  return (
    <PageStack>
      <PageHeader
        eyebrow="通知与规则"
        title="通知规则"
        description="决定哪些变化在何时通知谁。任何规则都不会扩大内容访问范围；预演与线上使用同一套判断且无副作用。"
        actions={
          <>
            <Button variant="secondary" size="sm" className="h-9" onClick={() => listQuery.refresh()} disabled={listQuery.loading}>
              <RefreshCw className="size-3.5" aria-hidden="true" />刷新
            </Button>
            <Button size="sm" className="h-9" onClick={openCreate}><Plus className="size-3.5" aria-hidden="true" />新建规则</Button>
          </>
        }
      />

      {formOpen ? (
        <Card id="rule-form" size="compact" className="scroll-mt-20 gap-4">
          <CardHeader className="px-4 sm:px-5">
            <CardTitle as="h2" className="text-base font-semibold">{editingId ? "编辑规则（保存后生成新版本）" : "新建规则草稿"}</CardTitle>
            <p className="text-xs leading-5 text-muted-foreground">条件字段与操作符均来自白名单；保存草稿不会立即通知，需在列表中启用。</p>
          </CardHeader>
          <CardContent className="px-4 sm:px-5">
            <form onSubmit={saveRule} className="space-y-4" key={formVersion}>
              {formError ? (
                <InlineAlert variant="danger" title="规则尚未保存">
                  {typeof formError === "string" ? formError : apiFieldMessage ?? formError.message}
                </InlineAlert>
              ) : null}
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <FormField label="规则名称" htmlFor="rule-name" required><Input id="rule-name" value={form.name} onChange={(value) => updateForm({ name: value })} placeholder="例如：模型发布高优先级提醒" disabled={saving} /></FormField>
                <FieldSelect label="所属范围" value={effectiveScope || (scopeOptions[0]?.value ?? "")} onValueChange={(value) => updateForm({ scopeId: value })} options={scopeOptions.length ? scopeOptions : [{ value: "none", label: "暂无可用范围" }]} disabled={saving || scopeOptions.length === 0} />
                <FieldSelect label="匹配模式" value={form.mode} onValueChange={(value) => updateForm({ mode: value })} options={MODE_OPTIONS} disabled={saving} />
                <FieldSelect label="条件关系" value={form.matchMode} onValueChange={(value) => updateForm({ matchMode: value })} options={MATCH_OPTIONS} disabled={saving} />
              </div>

              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <p className="text-sm font-medium text-foreground">触发条件</p>
                  <Button variant="secondary" size="sm" type="button" onClick={() => updateForm({ conditions: [...form.conditions, { field: "keyword", op: "contains", value: "" }] })} disabled={saving || form.conditions.length >= 30}>
                    <Plus className="size-3.5" aria-hidden="true" />添加条件
                  </Button>
                </div>
                {form.conditions.map((condition, index) => (
                  <div key={index} className="grid gap-2 rounded-xl border border-border bg-background/55 p-2.5 sm:grid-cols-[1fr_1fr_1.4fr_auto]">
                    <FieldSelect value={condition.field} onValueChange={(value) => updateCondition(index, { field: value })} options={FIELD_OPTIONS} ariaLabel={`第 ${index + 1} 条条件字段`} disabled={saving} />
                    <FieldSelect value={condition.op} onValueChange={(value) => updateCondition(index, { op: value })} options={OP_OPTIONS} ariaLabel={`第 ${index + 1} 条条件操作符`} disabled={saving} />
                    <Input value={condition.value} onChange={(value) => updateCondition(index, { value })} placeholder={condition.op === "in" ? "多个值用逗号分隔" : condition.op === "gte" || condition.op === "lte" ? "数字，例如 75" : condition.op === "contains" && condition.field === "keyword" ? "关键词" : "比较值"} aria-label={`第 ${index + 1} 条条件比较值`} disabled={saving} />
                    <Button variant="ghost" size="icon" type="button" aria-label="删除条件" onClick={() => updateForm({ conditions: form.conditions.filter((_, i) => i !== index) })} disabled={saving || form.conditions.length <= 1}><Trash2 className="size-4" aria-hidden="true" /></Button>
                  </div>
                ))}
              </div>

              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <FormField label="排除词（逗号或换行分隔）" htmlFor="rule-exclude"><Textarea id="rule-exclude" rows={2} value={form.excludeKeywords} onChange={(event) => updateForm({ excludeKeywords: event.target.value })} placeholder="招聘, 广告" disabled={saving} /></FormField>
                <FieldSelect label="通知渠道" value={form.channelKind} onValueChange={(value) => updateForm({ channelKind: value, channelId: "" })} options={CHANNEL_OPTIONS} disabled={saving} />
                <FieldSelect label={form.channelKind === "in_app" ? "站内渠道（可选）" : "已审批渠道"} value={form.channelId} onValueChange={(value) => updateForm({ channelId: value })} options={channelOptions} hint={channelHint} disabled={saving} />
                <FieldSelect label="时区" value={form.timezone} onValueChange={(value) => updateForm({ timezone: value })} options={TZ_OPTIONS} disabled={saving} />
                <FormField label="每日即时限额" htmlFor="rule-limit" hint="超出限额进入摘要；0 表示不即时发送"><Input id="rule-limit" type="number" value={form.dailyLimit} onChange={(value) => updateForm({ dailyLimit: value })} disabled={saving} /></FormField>
                <div className="rounded-xl border border-border bg-background/55 px-3.5 py-2.5 sm:col-span-2">
                  <div className="flex items-center justify-between gap-3"><p className="text-sm font-medium text-foreground">静默时段</p><Switch checked={form.quietEnabled} onCheckedChange={(value) => updateForm({ quietEnabled: value })} ariaLabel="启用静默时段" disabled={saving} /></div>
                  {form.quietEnabled ? (
                    <div className="mt-2 grid grid-cols-2 gap-2">
                      <FormField label="开始" htmlFor="rule-quiet-from"><input id="rule-quiet-from" type="time" className="native-field" value={form.quietFrom} onChange={(event) => updateForm({ quietFrom: event.target.value })} disabled={saving} /></FormField>
                      <FormField label="结束" htmlFor="rule-quiet-to"><input id="rule-quiet-to" type="time" className="native-field" value={form.quietTo} onChange={(event) => updateForm({ quietTo: event.target.value })} disabled={saving} /></FormField>
                    </div>
                  ) : null}
                </div>
              </div>

              {form.channelKind !== "in_app" && channelsQuery.data && !externalDeliveryReady ? (
                <InlineAlert variant="warning" title="外部投递总开关未开启">
                  当前部署配置或运行时策略未开启外部投递，保存外部渠道规则会被后端拒绝；可先改用站内通知，待管理员开启后再编辑规则。
                </InlineAlert>
              ) : null}

              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-xs leading-5 text-muted-foreground">外部渠道需先由管理员完成审批并开启，且同时开启环境变量与运行时外部投递策略；否则请使用站内通知。</p>
                <div className="flex flex-wrap gap-2">
                  <Button variant="secondary" size="sm" type="button" onClick={() => { setFormOpen(false); setFormError(null); }} disabled={saving}>取消</Button>
                  <Button variant="secondary" size="sm" type="button" onClick={() => void previewCurrent()} disabled={previewing || saving}><Play className="size-3.5" aria-hidden="true" />{previewing ? "正在预演…" : "预演近 7 天"}</Button>
                  <Button type="submit" size="sm" disabled={saving}><Save className="size-3.5" aria-hidden="true" />{saving ? "正在保存…" : editingId ? "保存为新版本" : "保存草稿"}</Button>
                </div>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      {previewError ? <InlineAlert variant="danger" title="预演未完成">{previewError.message || "请检查规则条件后重试。"}</InlineAlert> : null}
      {preview ? (
        <Card size="compact" className="gap-4 border-[color-mix(in_oklab,var(--primary)_30%,var(--border))]">
          <CardHeader className="flex flex-wrap items-center justify-between gap-2 px-4 sm:px-5">
            <div><CardTitle as="h2" className="text-base font-semibold">预演结果</CardTitle><p className="mt-0.5 text-xs text-muted-foreground">{previewLabel} · 使用与线上相同的决策判断，无副作用</p></div>
            <StatusBadge tone="success" label="实际发送 0" showIcon={false} />
          </CardHeader>
          <CardContent className="space-y-4 px-4 sm:px-5">
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
              {[["命中", preview.matched], ["即时", preview.immediate], ["静默延后", preview.deferred], ["被抑制", preview.suppressed], ["实际发送", preview.sent]].map(([label, value]) => (
                <div key={String(label)} className="rounded-xl border border-border bg-background/55 px-3 py-2.5"><p className="text-xs text-muted-foreground">{label}</p><p className="num mt-0.5 text-xl font-semibold text-foreground">{String(value)}</p></div>
              ))}
            </div>
            {preview.evaluatedEvents !== undefined ? <p className="num text-xs text-muted-foreground">评估事件：{preview.evaluatedEvents} 条</p> : null}
            {Object.keys(preview.reasons).length > 0 ? (
              <div><p className="mb-1.5 text-sm font-semibold text-foreground">抑制 / 延后原因</p><div className="flex flex-wrap gap-1.5">{Object.entries(preview.reasons).map(([key, value]) => <span key={key} className="chip">{REASON_LABELS[key] ?? key}：{String(value)}</span>)}</div></div>
            ) : null}
            <div>
              <p className="mb-1.5 text-sm font-semibold text-foreground">样例（最多 5 条）</p>
              {preview.samples.length === 0 ? <p className="text-sm text-muted-foreground">当前 7 天内没有匹配样例。</p> : (
                <ul className="space-y-2">
                  {preview.samples.map((sample, index) => {
                    const eventId = optionalText(sample.eventId ?? sample.event_id);
                    const reasons = Array.isArray(sample.reasons) ? sample.reasons.map(toRecord) : [];
                    return (
                      <li key={`${eventId ?? "sample"}-${index}`} className="rounded-xl border border-border/80 bg-background/55 px-3.5 py-2.5">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          {eventId ? <Link href={`/events/${encodeURIComponent(eventId)}`} className="text-sm font-medium text-foreground hover:text-[var(--primary)]">{toText(sample.title, eventId)}</Link> : <span className="text-sm font-medium text-foreground">{toText(sample.title, "样例")}</span>}
                          <span className="num text-xs text-muted-foreground">{fmtDateTime(sample.deliveryAt ?? sample.delivery_at)}</span>
                        </div>
                        {reasons.length > 0 ? <p className="mt-1.5 text-xs leading-5 text-muted-foreground">{reasons.map((reason, i) => `${FIELD_LABELS[toText(reason.field)] ?? toText(reason.field)}：${reason.matched === false ? "未匹配" : "匹配"}`).join(" · ")}</p> : null}
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
            <p className="rounded-xl border border-dashed border-border px-3.5 py-2.5 text-xs leading-5 text-muted-foreground">预演不写入投递记录、不消耗限额、不触发任何外部发送。「实际发送 0」是预演本身的固定结果。</p>
          </CardContent>
        </Card>
      ) : null}

      <section className="space-y-3" aria-labelledby="rules-list-heading">
        <SectionHeading id="rules-list-heading" title="已有规则" meta={`${rules.length} 条`} />
        {listQuery.loading && !listQuery.data ? <LoadingState label="正在读取规则…" rows={4} /> : listQuery.error && !listQuery.data ? <ErrorState error={listQuery.error} onRetry={listQuery.refresh} /> : rules.length === 0 ? (
          <EmptyState icon={BellRing} title="当前范围还没有通知规则" description="新建规则后先预演近 7 天命中与抑制情况，再决定是否启用。" action={<Button size="sm" onClick={openCreate}>新建规则</Button>} />
        ) : (
          <div className="space-y-3">
            {rules.map((rule, index) => {
              const id = toText(rule.id, `rule-${index}`);
              const busy = rowBusy === id;
              const stats = toRecord(rule.stats7d ?? rule.stats ?? rule.stats_7d);
              const matched = optionalNumber(stats.matched ?? rule.matched7d ?? rule.matched_7d);
              const sent = optionalNumber(stats.sent ?? rule.sent7d ?? rule.sent_7d);
              const suppressed = optionalNumber(stats.suppressed ?? rule.suppressed7d ?? rule.suppressed_7d);
              const lastError = optionalText(rule.lastError ?? rule.last_error ?? rule.lastException ?? stats.lastError ?? stats.last_error);
              const status = toText(rule.status, rule.enabled ? "enabled" : "draft");
              return (
                <Card key={id} size="compact" className="gap-3 py-4">
                  <CardHeader className="px-4 sm:px-5">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <CardTitle as="h2" className="text-[15px] font-semibold">{toText(rule.name, "未命名规则")}</CardTitle>
                          <StatusBadge kind="rule" value={status} />
                          <span className="chip">{toText(rule.mode, "event") === "post" ? "原始资讯模式" : "事件模式"}</span>
                          <span className="num chip">v{toText(rule.version, "1")}</span>
                        </div>
                        <p className="mt-1.5 text-xs leading-5 text-muted-foreground">范围 {toText(rule.scopeId ?? rule.scope_id, "—")} · 时区 {toText(rule.timezone, "—")} · 每日限额 {toText(rule.dailyLimit ?? rule.daily_limit, "—")} · 静默 {optionalText(toRecord(rule.quiet).from) || optionalText(toRecord(rule.quiet).to) ? `${toText(toRecord(rule.quiet).from, "—")}–${toText(toRecord(rule.quiet).to, "—")}` : "未启用"}</p>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Button variant="secondary" size="sm" onClick={() => void previewSaved(rule)} disabled={previewing || busy}><Play className="size-3.5" aria-hidden="true" />预演</Button>
                        <Button variant="secondary" size="sm" onClick={() => startEdit(rule)} disabled={busy}><Pencil className="size-3.5" aria-hidden="true" />编辑</Button>
                        {status !== "enabled" && status !== "archived" ? <Button size="sm" onClick={() => void setRuleStatus(rule, "enabled")} disabled={busy}><Power className="size-3.5" aria-hidden="true" />启用</Button> : null}
                        {status === "enabled" ? <Button variant="secondary" size="sm" onClick={() => void setRuleStatus(rule, "paused")} disabled={busy}><Power className="size-3.5" aria-hidden="true" />暂停</Button> : null}
                        <Button variant="ghost" size="icon" aria-label="复制规则" title="复制为草稿" onClick={() => void duplicateRule(rule)} disabled={busy}><Copy className="size-4" aria-hidden="true" /></Button>
                        {status !== "archived" ? <Button variant="ghost" size="icon" aria-label="归档规则" title="归档" onClick={() => void setRuleStatus(rule, "archived")} disabled={busy} className="text-muted-foreground hover:text-destructive"><Trash2 className="size-4" aria-hidden="true" /></Button> : null}
                      </div>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-2 px-4 sm:px-5">
                    <p className="num text-sm text-foreground/85">近 7 天：命中 {matched ?? "—"} · 发送 {sent ?? "—"} · 抑制 {suppressed ?? "—"}</p>
                    <p className="text-xs text-muted-foreground">最近异常：{lastError ?? "暂无异常"}</p>
                    {status === "archived" ? <p className="text-xs text-muted-foreground">已归档规则不再匹配新变化。</p> : null}
                  </CardContent>
                </Card>
              );
            })}
          </div>
        )}
      </section>
    </PageStack>
  );
}
