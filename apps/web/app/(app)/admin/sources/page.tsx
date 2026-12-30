"use client";

import { useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { Eye, Pause, Play, Plus, RefreshCw, Rss, Upload } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, CardHeader, CardTitle, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { SourceCatalogPanel } from "@/components/source-catalog";
import { ApiError, patch, post, toApiError, withQuery } from "@/lib/api";
import { fmtDateTime, fmtRelative } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { providerLabel, rightsLabel } from "@/lib/labels";
import { isRecord, listOf, optionalNumber, optionalText, textList, toRecord, toText, type AnyRecord } from "@/lib/normalize";
import { buttonClass, cn } from "@/lib/ui";

const PROVIDER_OPTIONS = [
  { value: "rss", label: "RSS / Atom" },
  { value: "json_api", label: "JSON API" },
  { value: "web_diff", label: "网页差异" },
  { value: "manual", label: "人工 / 样例" },
];
const RIGHTS_OPTIONS = [
  { value: "excerpt", label: "获准片段" },
  { value: "link_only", label: "仅原文链接" },
  { value: "licensed_full", label: "授权全文" },
];

function pretty(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string") return value;
  try { return JSON.stringify(value, null, 2); } catch { return String(value); }
}

function previewHighlights(payload: unknown): { lines: string[]; samples: AnyRecord[] } {
  const record = toRecord(payload);
  const lines: string[] = [];
  for (const key of ["message", "summary", "risk", "note", "warning"]) {
    if (optionalText(record[key])) lines.push(toText(record[key]));
  }
  for (const value of [record.warnings, record.riskNotes, record.risks, record.notes]) {
    for (const line of textList(value)) if (!lines.includes(line)) lines.push(line);
  }
  const candidates = record.samples ?? record.items ?? record.normalized ?? record.entries ?? record.preview ?? [];
  const samples = listOf(candidates);
  const count = optionalNumber(record.count ?? record.total ?? record.itemCount);
  if (count !== null) lines.push(`识别到 ${count} 条样例`);
  return { lines, samples };
}

export default function AdminSourcesPage() {
  const { scopeId, scopes } = useSession();
  const scopeQ = scopeId ? { scopeId } : {};
  const listQuery = useApi<unknown>(withQuery("/sources", { ...scopeQ, limit: 100 }));
  const sources = useMemo(() => listOf(listQuery.data), [listQuery.data]);
  const initialScope = scopeId || scopes[0]?.id || "company";

  const [mode, setMode] = useState<"none" | "create" | "preview">("none");
  const [name, setName] = useState("");
  const [provider, setProvider] = useState("rss");
  const [url, setUrl] = useState("");
  const [rights, setRights] = useState("excerpt");
  const [formScope, setFormScope] = useState(initialScope);
  const [scheduleSeconds, setScheduleSeconds] = useState("3600");
  const [configText, setConfigText] = useState("");
  const [createBusy, setCreateBusy] = useState(false);
  const [createError, setCreateError] = useState<ApiError | null>(null);

  const [previewUrl, setPreviewUrl] = useState("");
  const [previewProvider, setPreviewProvider] = useState("rss");
  const [previewSample, setPreviewSample] = useState("");
  const [previewFallback, setPreviewFallback] = useState("");
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewError, setPreviewError] = useState<ApiError | null>(null);
  const [previewResult, setPreviewResult] = useState<unknown>(null);

  const [rowBusy, setRowBusy] = useState<string | null>(null);
  const [rowError, setRowError] = useState<string | null>(null);
  const [backfillId, setBackfillId] = useState<string | null>(null);
  const [backfillSample, setBackfillSample] = useState("");
  const [backfillDays, setBackfillDays] = useState("7");
  const [backfillLimit, setBackfillLimit] = useState("100");
  const [backfillResult, setBackfillResult] = useState<{ sourceId: string; summary: AnyRecord } | null>(null);

  const scopeOptions = scopes.length ? scopes.map((scope) => ({ value: scope.id, label: scope.name })) : [{ value: initialScope, label: "默认组织范围" }];

  const createSource = async (event: FormEvent) => {
    event.preventDefault();
    setCreateError(null);
    if (!name.trim()) { setCreateError(new ApiError("请填写来源名称", { fieldErrors: { name: ["请填写来源名称"] } })); return; }
    if (!url.trim()) { setCreateError(new ApiError("请填写来源地址", { fieldErrors: { url: ["请填写来源地址"] } })); return; }
    const seconds = Number(scheduleSeconds);
    if (!Number.isFinite(seconds) || seconds < 0) { setCreateError(new ApiError("采集间隔必须为不小于 0 的秒数")); return; }
    let config: unknown = {};
    if (configText.trim()) {
      try { config = JSON.parse(configText); } catch { setCreateError(new ApiError("配置 JSON 格式有误")); return; }
      if (!isRecord(config)) { setCreateError(new ApiError("配置必须是 JSON 对象")); return; }
    }
    setCreateBusy(true);
    try {
      await post("/sources", { name: name.trim(), provider, url: url.trim(), rights, scopeId: formScope, scheduleSeconds: seconds, config });
      toast.success("来源已创建");
      setName(""); setUrl(""); setConfigText(""); setMode("none");
      listQuery.refresh();
    } catch (err) {
      setCreateError(toApiError(err));
    } finally {
      setCreateBusy(false);
    }
  };

  const runPreview = async (event: FormEvent) => {
    event.preventDefault();
    setPreviewError(null);
    setPreviewResult(null);
    if (!previewUrl.trim()) { setPreviewError(new ApiError("请填写待试取的来源地址")); return; }
    setPreviewBusy(true);
    try {
      const payload: Record<string, unknown> = { provider: previewProvider, url: previewUrl.trim() };
      if (previewSample.trim()) payload.sample = previewSample.trim();
      if (previewFallback.trim()) payload.fallback = previewFallback.trim();
      const response = await post<unknown>("/sources/preview", payload);
      setPreviewResult(response.data);
      toast.success("试取预览已返回，未写入任何数据");
    } catch (err) {
      setPreviewError(toApiError(err));
    } finally {
      setPreviewBusy(false);
    }
  };

  const toggleState = async (source: AnyRecord) => {
    const id = toText(source.id);
    const state = toText(source.state, "active");
    setRowBusy(id); setRowError(null);
    try {
      await patch(`/sources/${encodeURIComponent(id)}`, { state: state === "active" ? "paused" : "active" });
      toast.success(state === "active" ? "来源已暂停" : "来源已恢复采集");
      listQuery.refresh();
    } catch (err) {
      setRowError(toApiError(err).message || "更新来源状态失败");
    } finally {
      setRowBusy(null);
    }
  };

  const submitBackfill = async (event: FormEvent, source: AnyRecord) => {
    event.preventDefault();
    const id = toText(source.id);
    setRowBusy(id); setRowError(null);
    if (!backfillSample.trim()) { setRowError("请提供用于回补的样例内容（sample）"); setRowBusy(null); return; }
    const days = Number(backfillDays);
    const limit = Number(backfillLimit);
    if (!Number.isFinite(days) || days < 1 || days > 7) { setRowError("回补窗口应为 1–7 天"); setRowBusy(null); return; }
    if (!Number.isFinite(limit) || limit < 1 || limit > 100) { setRowError("单次回补最多 100 条"); setRowBusy(null); return; }
    try {
      const response = await post<unknown>(`/sources/${encodeURIComponent(id)}/backfills`, { sample: backfillSample.trim(), days, limit });
      setBackfillResult({ sourceId: id, summary: toRecord(response.data) });
      toast.success("历史回补已执行，不触发外发");
      setBackfillSample("");
      listQuery.refresh();
    } catch (err) {
      setRowError(toApiError(err).message || "回补失败，请检查样例格式。");
    } finally {
      setRowBusy(null);
    }
  };

  const previewParsed = previewResult ? previewHighlights(previewResult) : null;
  const previewRecord = toRecord(previewResult);
  const dryRunFlag = previewRecord.dryRun ?? previewRecord.dry_run;
  const writtenCount = optionalNumber(previewRecord.written ?? previewRecord.sideEffects);

  return (
    <PageStack>
      <PageHeader
        eyebrow="管理端"
        title="来源管理"
        description="试取预览不写入来源、游标或原始资讯；添加来源、暂停/恢复采集与历史回补都保留状态与限制说明。"
        actions={
          <>
            <Link href="/watch" className={buttonClass("secondary", "sm", "h-9")}>来源分组管理</Link>
            <Link href="/submit" className={buttonClass("secondary", "sm", "h-9")}>人工提交</Link>
            <Button variant="secondary" size="sm" className="h-9" onClick={() => setMode(mode === "preview" ? "none" : "preview")}><Eye className="size-3.5" aria-hidden="true" />试取预览</Button>
            <Button size="sm" className="h-9" onClick={() => setMode(mode === "create" ? "none" : "create")}><Plus className="size-3.5" aria-hidden="true" />添加来源</Button>
          </>
        }
      />

      <SourceCatalogPanel
        scopeOptions={scopeOptions}
        defaultScope={formScope}
        onImported={() => listQuery.refresh()}
      />

      {mode === "preview" ? (
        <Card size="compact" className="gap-4">
          <CardHeader className="px-4 sm:px-5"><CardTitle as="h2" className="text-base font-semibold">试取预览（Dry-run）</CardTitle><p className="text-xs leading-5 text-muted-foreground">只拉取并标准化少量样例，显示风险提示；不会创建来源、写游标或写入任何业务数据。</p></CardHeader>
          <CardContent className="space-y-3 px-4 sm:px-5">
            {previewError ? <InlineAlert variant="danger" title="试取未完成">{previewError.message || "请检查地址、类型与样例内容。"}</InlineAlert> : null}
            <form onSubmit={runPreview} className="space-y-3">
              <div className="grid gap-3 sm:grid-cols-3">
                <FieldSelect label="来源类型" value={previewProvider} onValueChange={setPreviewProvider} options={PROVIDER_OPTIONS} disabled={previewBusy} />
                <FormField label="来源地址" htmlFor="preview-source-url" required><Input id="preview-source-url" value={previewUrl} onChange={setPreviewUrl} placeholder="https://example.com/feed.xml" disabled={previewBusy} /></FormField>
                <div className="rounded-xl border border-border bg-background/55 px-3.5 py-2.5 text-xs leading-5 text-muted-foreground"><p className="font-medium text-foreground/85">风险提示</p><p>只允许公网 http(s) 或获准的样例；不绕过登录、付费墙或平台风控。仅许可原文链接的来源不会产出正文片段。</p></div>
              </div>
              <FormField label="样例内容（可选；用于本地解析演示，不访问外网）" htmlFor="preview-source-sample"><Textarea id="preview-source-sample" rows={3} value={previewSample} onChange={(event) => setPreviewSample(event.target.value)} placeholder="粘贴 RSS XML 或 JSON 样例" disabled={previewBusy} /></FormField>
              {previewProvider === "web_diff" ? <FormField label="对比基线（web_diff 可选）" htmlFor="preview-source-fallback"><Textarea id="preview-source-fallback" rows={2} value={previewFallback} onChange={(event) => setPreviewFallback(event.target.value)} disabled={previewBusy} /></FormField> : null}
              <div className="flex justify-end gap-2"><Button variant="secondary" size="sm" type="button" onClick={() => setMode("none")} disabled={previewBusy}>关闭</Button><Button type="submit" size="sm" disabled={previewBusy}>{previewBusy ? "正在试取…" : "试取预览"}</Button></div>
            </form>
            {previewResult ? (
              <div className="space-y-3 rounded-xl border border-border bg-background/55 p-3.5">
                <div className="flex flex-wrap items-center gap-2"><StatusBadge tone="info" label={dryRunFlag === false ? "已返回预览" : "仅试取 · 未写入"} showIcon={false} />{writtenCount !== null ? <span className="num chip">写入 {writtenCount} 条</span> : null}</div>
                {previewParsed?.lines.map((line, index) => <p key={index} className="text-sm leading-6 text-foreground/85">{line}</p>)}
                {previewParsed && previewParsed.samples.length > 0 ? (
                  <ul className="space-y-1.5">
                    {previewParsed.samples.slice(0, 5).map((sample, index) => (
                      <li key={index} className="rounded-lg border border-border/80 bg-card px-3 py-2 text-sm"><p className="font-medium text-foreground">{toText(sample.title ?? sample.headline ?? sample.summary, "未命名样例")}</p><p className="mt-0.5 break-all text-xs text-muted-foreground">{toText(sample.url ?? sample.link ?? sample.publishedAt ?? sample.published_at ?? "")}</p></li>
                    ))}
                  </ul>
                ) : null}
                <details className="text-xs"><summary className="cursor-pointer text-muted-foreground hover:text-foreground">查看返回的标准化样例</summary><pre className="mt-2 max-h-72 overflow-auto rounded-lg border border-border bg-card p-3 font-mono leading-5 whitespace-pre-wrap break-words text-foreground/80">{pretty(previewResult)}</pre></details>
              </div>
            ) : null}
          </CardContent>
        </Card>
      ) : null}

      {mode === "create" ? (
        <Card size="compact" className="gap-4">
          <CardHeader className="px-4 sm:px-5"><CardTitle as="h2" className="text-base font-semibold">添加来源</CardTitle></CardHeader>
          <CardContent className="px-4 sm:px-5">
            <form onSubmit={createSource} className="space-y-3">
              {createError ? <InlineAlert variant="danger" title="来源未创建">{createError.message}{createError.fieldErrors && Object.keys(createError.fieldErrors).length ? `（${Object.values(createError.fieldErrors).flat().join("；")}）` : ""}</InlineAlert> : null}
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                <FormField label="来源名称" htmlFor="source-name" required><Input id="source-name" value={name} onChange={setName} placeholder="例如：官方模型博客" disabled={createBusy} /></FormField>
                <FieldSelect label="来源类型" value={provider} onValueChange={setProvider} options={PROVIDER_OPTIONS} disabled={createBusy} />
                <FormField label="来源地址" htmlFor="source-url" required><Input id="source-url" value={url} onChange={setUrl} placeholder="https://example.com/feed.xml" disabled={createBusy} /></FormField>
                <FieldSelect label="内容许可等级" value={rights} onValueChange={setRights} options={RIGHTS_OPTIONS} disabled={createBusy} />
                <FieldSelect label="所属范围" value={formScope} onValueChange={setFormScope} options={scopeOptions} disabled={createBusy} />
                <FormField label="采集间隔（秒）" htmlFor="source-schedule"><Input id="source-schedule" type="number" value={scheduleSeconds} onChange={setScheduleSeconds} disabled={createBusy} /></FormField>
              </div>
              <FormField label="扩展配置 JSON（可选）" htmlFor="source-config" hint="不要粘贴任何密钥或 Cookie；仅填写公开抓取所需的非敏感配置。"><Textarea id="source-config" rows={2} value={configText} onChange={(event) => setConfigText(event.target.value)} placeholder='{"lang":"zh"}' disabled={createBusy} /></FormField>
              <div className="flex justify-end gap-2"><Button variant="secondary" size="sm" type="button" onClick={() => setMode("none")} disabled={createBusy}>取消</Button><Button type="submit" size="sm" disabled={createBusy}>{createBusy ? "正在创建…" : "创建来源"}</Button></div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      <SectionHeading title="来源列表" meta={`${sources.length} 个`} action={<Button variant="ghost" size="sm" onClick={() => listQuery.refresh()} disabled={listQuery.loading}><RefreshCw className={cn("size-3.5", listQuery.loading && "animate-spin")} aria-hidden="true" />刷新</Button>} />
      {rowError ? <InlineAlert variant="danger" title="来源操作未完成">{rowError}</InlineAlert> : null}
      {backfillResult ? (
        <InlineAlert variant="success" title="历史回补已完成">
          新增 {toText(backfillResult.summary.createdPosts ?? backfillResult.summary.created, "0")} 条，更新 {toText(backfillResult.summary.updatedRevisions ?? backfillResult.summary.updated, "0")} 条，跳过 {toText(backfillResult.summary.skipped, "0")} 条；已抑制通知投递（suppress_delivery），不触发外发。{toText(backfillResult.summary.outsideWindow, "0") !== "0" ? `窗口外 ${toText(backfillResult.summary.outsideWindow)} 条未纳入。` : ""}
        </InlineAlert>
      ) : null}

      {listQuery.loading && !listQuery.data ? <LoadingState label="正在读取来源…" rows={4} /> : listQuery.error && !listQuery.data ? <ErrorState error={listQuery.error} onRetry={listQuery.refresh} /> : sources.length === 0 ? (
        <EmptyState icon={Rss} title="当前范围还没有来源" description="先添加一个允许采集的来源，或通过人工提交线索。" action={<Button size="sm" onClick={() => setMode("create")}>添加来源</Button>} />
      ) : (
        <div className="space-y-3">
          {sources.map((source, index) => {
            const id = toText(source.id, `source-${index}`);
            const state = toText(source.state, "active");
            const busy = rowBusy === id;
            const lastRun = source.lastRunAt ?? source.last_run_at;
            const lastOk = source.lastOkAt ?? source.last_ok_at;
            const lastError = optionalText(source.lastError ?? source.last_error);
            const failures = optionalNumber(source.consecutiveFailures ?? source.consecutive_failures);
            return (
              <Card key={id} size="compact" className="gap-3 py-4">
                <CardHeader className="px-4 sm:px-5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2"><CardTitle as="h2" className="text-[15px] font-semibold">{toText(source.name, "未命名来源")}</CardTitle><StatusBadge kind="source" value={state} /><span className="chip">{providerLabel(source.provider)}</span><span className="chip">{rightsLabel(source.rights)}</span></div>
                      <p className="mt-1 break-all text-xs text-muted-foreground">{toText(source.url)}</p>
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      <Button variant="secondary" size="sm" onClick={() => void toggleState(source)} disabled={busy}>{state === "active" ? <Pause className="size-3.5" aria-hidden="true" /> : <Play className="size-3.5" aria-hidden="true" />}{state === "active" ? "暂停" : "恢复采集"}</Button>
                      <Button variant="secondary" size="sm" onClick={() => { setBackfillId(backfillId === id ? null : id); setBackfillSample(""); setRowError(null); }} disabled={busy}><Upload className="size-3.5" aria-hidden="true" />历史回补</Button>
                    </div>
                  </div>
                </CardHeader>
                <CardContent className="space-y-2.5 px-4 sm:px-5">
                  <div className="grid gap-2 rounded-xl border border-border/75 bg-background/55 p-3 text-xs leading-5 sm:grid-cols-4">
                    <div><p className="text-muted-foreground">所属范围</p><p className="mt-0.5 text-foreground/85">{toText(source.scopeId ?? source.scope_id, "—")}</p></div>
                    <div><p className="text-muted-foreground">采集间隔</p><p className="num mt-0.5 text-foreground/85">{toText(source.scheduleSeconds ?? source.schedule_seconds, "—")} 秒</p></div>
                    <div><p className="text-muted-foreground">最近检查</p><p className="num mt-0.5 text-foreground/85">{lastRun ? `${fmtRelative(lastRun)}（${fmtDateTime(lastRun)}）` : "尚未运行"}</p></div>
                    <div><p className="text-muted-foreground">最近成功</p><p className="num mt-0.5 text-foreground/85">{lastOk ? fmtDateTime(lastOk) : "暂无"}</p></div>
                  </div>
                  <p className={cn("text-xs leading-5", lastError ? "text-destructive" : "text-muted-foreground")}>最近错误：{lastError ?? "暂无"}{failures !== null ? ` · 连续失败 ${failures} 次` : ""}</p>

                  {backfillId === id ? (
                    <form onSubmit={(event) => void submitBackfill(event, source)} className="space-y-3 rounded-xl border border-border bg-card/80 p-3.5">
                      <p className="text-sm font-semibold text-foreground">历史回补</p>
                      <p className="rounded-lg border border-[color-mix(in_oklab,var(--warning)_25%,var(--border))] bg-[color-mix(in_oklab,var(--warning)_7%,var(--card))] px-3 py-2 text-xs leading-5 text-foreground/85">回补仅写入历史资料并标记 historical，统一设置 suppress_delivery=true，不会触发规则发送或外部通知。单次窗口最多 7 天、最多 100 条；超出窗口或上限的条目会被跳过。</p>
                      <FormField label="回补样例（sample）" htmlFor={`backfill-sample-${id}`} required hint="按来源类型粘贴 RSS XML、JSON 或网页差异样例"><Textarea id={`backfill-sample-${id}`} rows={3} value={backfillSample} onChange={(event) => setBackfillSample(event.target.value)} placeholder="粘贴要回补的样例内容" disabled={busy} /></FormField>
                      <div className="grid max-w-md gap-3 sm:grid-cols-2">
                        <FormField label="历史窗口（1–7 天）" htmlFor={`backfill-days-${id}`}><Input id={`backfill-days-${id}`} type="number" value={backfillDays} onChange={setBackfillDays} disabled={busy} /></FormField>
                        <FormField label="单次上限（1–100 条）" htmlFor={`backfill-limit-${id}`}><Input id={`backfill-limit-${id}`} type="number" value={backfillLimit} onChange={setBackfillLimit} disabled={busy} /></FormField>
                      </div>
                      <div className="flex justify-end gap-2"><Button variant="secondary" size="sm" type="button" onClick={() => setBackfillId(null)} disabled={busy}>取消</Button><Button type="submit" size="sm" disabled={busy}>{busy ? "正在回补…" : "确认回补（抑制外发）"}</Button></div>
                    </form>
                  ) : null}
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}
    </PageStack>
  );
}
