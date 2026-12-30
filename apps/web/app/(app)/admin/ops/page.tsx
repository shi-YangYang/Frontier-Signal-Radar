"use client";

import { useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { Activity, DatabaseBackup, ExternalLink, RefreshCw, RotateCcw, Search } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, CardHeader, CardTitle, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FormField, Input } from "@/components/ui/form";
import { OpsDeliveriesPanel } from "@/components/ui/ops-deliveries-panel";
import { PageHeader, PageStack, SectionHeading, Toolbar } from "@/components/ui/page";
import { post, toApiError, withQuery, type ApiError } from "@/lib/api";
import { fmtBytes, fmtDateTime, fmtNumber, fmtRatio } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { DELIVERY_STATE_LABELS, ROLE_LABELS } from "@/lib/labels";
import { listOf, optionalNumber, optionalText, toBool, toRecord, toText, type AnyRecord } from "@/lib/normalize";
import { cn } from "@/lib/ui";

function toneFor(status: unknown): "success" | "warning" | "danger" | "neutral" | "info" {
  const value = toText(status).toLowerCase();
  if (["ok", "healthy", "completed", "succeeded", "delivered", "active"].includes(value)) return "success";
  if (["degraded", "warning", "retry_wait", "unknown", "scheduled", "pending", "queued", "not_configured", "database_only", "not_available"].includes(value)) return "warning";
  if (["error", "failed", "dead", "unavailable", "cancelled"].includes(value)) return "danger";
  return "neutral";
}

function pretty(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string") return value;
  try { return JSON.stringify(value, null, 2); } catch { return String(value); }
}

function sumNumericCounts(record: AnyRecord): number | null {
  const values = Object.entries(record)
    .filter(([key]) => !["total", "count", "byState", "byStatus"].includes(key))
    .map(([, value]) => optionalNumber(value))
    .filter((value): value is number => value !== null);
  return values.length > 0 ? values.reduce((sum, value) => sum + value, 0) : null;
}

export default function AdminOpsPage() {
  const { refresh: refreshSession } = useSession();
  const healthQuery = useApi<unknown>("/ops/health");
  const metricsQuery = useApi<unknown>("/ops/metrics");
  const usageQuery = useApi<unknown>("/usage");
  const jobsQuery = useApi<unknown>("/jobs?limit=30");
  const backupsQuery = useApi<unknown>("/backups");
  const drillsQuery = useApi<unknown>("/restore-drills");
  const [filters, setFilters] = useState({ action: "", objectType: "", actorId: "", dateFrom: "", dateTo: "" });
  const [draftFilters, setDraftFilters] = useState(filters);
  const [auditVersion, setAuditVersion] = useState(0);
  const auditQuery = useApi<unknown>(
    withQuery("/audit", {
      action: filters.action || undefined,
      objectType: filters.objectType || undefined,
      actorId: filters.actorId || undefined,
      dateFrom: filters.dateFrom || undefined,
      dateTo: filters.dateTo || undefined,
      limit: 100,
    }),
    { refreshKey: auditVersion },
  );

  const [backupBusy, setBackupBusy] = useState(false);
  const [drillBusy, setDrillBusy] = useState<string | null>(null);
  const [opsError, setOpsError] = useState<string | null>(null);
  const [drillMessage, setDrillMessage] = useState<string | null>(null);
  const [deliveryRefreshKey, setDeliveryRefreshKey] = useState(0);

  const health = useMemo(() => toRecord(healthQuery.data), [healthQuery.data]);
  const checks = useMemo(() => toRecord(health.checks), [health.checks]);
  const metrics = useMemo(() => toRecord(metricsQuery.data), [metricsQuery.data]);
  const usage = useMemo(() => toRecord(usageQuery.data), [usageQuery.data]);
  const jobs = useMemo(() => listOf(jobsQuery.data), [jobsQuery.data]);
  const backups = useMemo(() => listOf(backupsQuery.data), [backupsQuery.data]);
  const drills = useMemo(() => listOf(drillsQuery.data), [drillsQuery.data]);
  const audits = useMemo(() => listOf(auditQuery.data), [auditQuery.data]);
  const budget = toRecord(usage.budgetStatus ?? metrics.budgetStatus ?? health.budgetStatus);
  const budgetRatio = optionalNumber(budget.ratio) ?? 0;
  const budgetUsed = optionalNumber(budget.usedUsd) ?? 0;
  const budgetLimit = optionalNumber(budget.budgetUsd) ?? 0;
  const budgetWarning = Boolean(budget.warning) || budgetRatio >= 0.8;
  const budgetPaused = Boolean(budget.paused) || budgetRatio >= 1;
  const counts = toRecord(metrics.counts);
  const deliveries = toRecord(metrics.deliveriesByState);
  const byTask = listOf(usage.byTask);
  const teams = listOf(usage.teams ?? usage.usageByTeam);
  const totals = toRecord(usage.totals);
  const jobCounts = toRecord(health.jobs ?? metrics.jobsByState);
  const sourcesHealth = toRecord(health.sources);
  const degradedReasons = Array.isArray(health.degradedReasons) ? health.degradedReasons.map(String) : [];
  const healthErrors = listOf(health.errors);
  const gaps = listOf(sourcesHealth.gaps);

  const summaryCount = (...values: unknown[]): number | null => {
    for (const value of values) {
      const parsed = optionalNumber(value);
      if (parsed !== null) return parsed;
    }
    return null;
  };
  const metricsDeliveryRecord = toRecord(metrics.deliveries);
  const deliveryStatesRaw =
    metrics.deliveriesByState ?? metricsDeliveryRecord.byState ?? metrics.deliveries;
  const summaryDeliveryStates = toRecord(
    metrics.deliveriesByState ??
      metricsDeliveryRecord.byState ??
      (deliveryStatesRaw && typeof deliveryStatesRaw === "object" ? deliveryStatesRaw : undefined),
  );
  const summaryDeliveriesTotal =
    summaryCount(
      typeof metrics.deliveries === "number" ? metrics.deliveries : undefined,
      metrics.deliveriesTotal,
      metricsDeliveryRecord.total,
      counts.deliveries,
      summaryDeliveryStates.total,
      summaryDeliveryStates.count,
    ) ?? sumNumericCounts(summaryDeliveryStates);
  const metricsJobRecord = toRecord(metrics.jobs);
  const jobStatesRaw = metrics.jobsByState ?? metricsJobRecord.byState ?? metrics.jobs;
  const summaryJobStates = toRecord(
    metrics.jobsByState ??
      metricsJobRecord.byState ??
      (jobStatesRaw && typeof jobStatesRaw === "object" ? jobStatesRaw : undefined),
  );
  const summaryJobsTotal =
    summaryCount(
      typeof metrics.jobs === "number" ? metrics.jobs : undefined,
      metrics.jobsTotal,
      metricsJobRecord.total,
      counts.jobs,
      summaryJobStates.total,
      summaryJobStates.count,
    ) ?? sumNumericCounts(summaryJobStates);
  const summaryEvents = summaryCount(counts.events, metrics.events);
  const summaryPosts = summaryCount(counts.posts, metrics.posts);
  const summarySources = summaryCount(
    counts.sources,
    metrics.sourcesTotal,
    toRecord(metrics.sources).total,
    metrics.sources,
  );
  const summaryBudgetRecord = toRecord(metrics.budgetStatus ?? metrics.budget);
  const summaryBudget = Object.keys(summaryBudgetRecord).length > 0 ? summaryBudgetRecord : budget;
  const summaryBudgetUsed = optionalNumber(
    summaryBudget.usedUsd ?? summaryBudget.used_usd ?? summaryBudget.spentUsd,
  );
  const summaryBudgetLimit = optionalNumber(
    summaryBudget.budgetUsd ?? summaryBudget.budget_usd ?? summaryBudget.limitUsd,
  );
  const summaryBudgetRatio =
    optionalNumber(summaryBudget.ratio) ??
    (summaryBudgetUsed !== null && summaryBudgetLimit ? summaryBudgetUsed / summaryBudgetLimit : null);
  const summaryBudgetPaused =
    Boolean(summaryBudget.paused) || (summaryBudgetRatio !== null && summaryBudgetRatio >= 1);
  const summaryBudgetWarning =
    Boolean(summaryBudget.warning) ||
    summaryBudgetPaused ||
    (summaryBudgetRatio !== null && summaryBudgetRatio >= 0.8);
  const summaryModel = toRecord(metrics.model);
  const summaryDegradedReasons: string[] = [];
  if (Array.isArray(metrics.degradedReasons)) {
    summaryDegradedReasons.push(...metrics.degradedReasons.map(String));
  }
  if (Array.isArray(summaryModel.degradedReasons)) {
    summaryDegradedReasons.push(...summaryModel.degradedReasons.map(String));
  }
  if (summaryDegradedReasons.length === 0 && degradedReasons.length > 0) {
    summaryDegradedReasons.push(...degradedReasons);
  }
  const summaryDegraded =
    toBool(metrics.degraded) ||
    toText(metrics.status).toLowerCase() === "degraded" ||
    toBool(summaryModel.degraded) ||
    toText(summaryModel.status).toLowerCase() === "degraded" ||
    summaryDegradedReasons.length > 0 ||
    summaryBudgetWarning ||
    summaryBudgetPaused;
  const summaryMetricsTiles: Array<{ label: string; value: string; detail?: string }> = [
    { label: "事件", value: summaryEvents === null ? "—" : fmtNumber(summaryEvents) },
    { label: "原始资讯", value: summaryPosts === null ? "—" : fmtNumber(summaryPosts) },
    { label: "来源", value: summarySources === null ? "—" : fmtNumber(summarySources) },
    {
      label: "投递",
      value: summaryDeliveriesTotal === null ? "—" : fmtNumber(summaryDeliveriesTotal),
      detail:
        Object.keys(summaryDeliveryStates).length > 0
          ? `失败 ${toText(summaryDeliveryStates.failed, "—")} · 未知 ${toText(summaryDeliveryStates.unknown, "—")}`
          : undefined,
    },
    {
      label: "后台任务",
      value: summaryJobsTotal === null ? "—" : fmtNumber(summaryJobsTotal),
      detail:
        Object.keys(summaryJobStates).length > 0
          ? `排队 ${toText(summaryJobStates.queued, "—")} · 失败 ${toText(summaryJobStates.failed, "—")}`
          : undefined,
    },
    {
      label: "模型预算",
      value:
        summaryBudgetUsed !== null && summaryBudgetLimit !== null
          ? `$${fmtNumber(summaryBudgetUsed, "0")} / $${fmtNumber(summaryBudgetLimit, "0")}`
          : summaryBudgetRatio !== null
            ? fmtRatio(summaryBudgetRatio, 0)
            : "—",
      detail: summaryBudgetPaused
        ? "预算已用尽"
        : summaryBudgetWarning
          ? "超过 80% 告警线"
          : summaryBudgetRatio !== null
            ? `已用 ${fmtRatio(summaryBudgetRatio, 0)}`
            : undefined,
    },
  ];
  const metricsGeneratedAt = optionalText(metrics.generatedAt ?? metrics.generated_at);

  const refreshAll = async () => {
    healthQuery.refresh(); metricsQuery.refresh(); usageQuery.refresh(); jobsQuery.refresh();
    backupsQuery.refresh(); drillsQuery.refresh(); auditQuery.refresh(); setAuditVersion((value) => value + 1);
    setDeliveryRefreshKey((value) => value + 1);
    await refreshSession();
  };

  const applyAuditFilters = (event: FormEvent) => {
    event.preventDefault();
    setFilters(draftFilters);
    setAuditVersion((value) => value + 1);
  };

  const createBackup = async () => {
    if (backupBusy) return;
    setBackupBusy(true); setOpsError(null);
    try {
      await post("/backups", {});
      toast.success("备份清单已创建");
      backupsQuery.refresh(); healthQuery.refresh(); metricsQuery.refresh();
    } catch (err) {
      setOpsError(toApiError(err).message || "创建备份失败，请稍后重试。");
    } finally { setBackupBusy(false); }
  };

  const runDrill = async (backupId?: string) => {
    setDrillBusy(backupId ?? "latest"); setOpsError(null); setDrillMessage(null);
    try {
      const response = await post<unknown>("/restore-drills", backupId ? { backupId } : {});
      const data = toRecord(response.data);
      const checkList = Array.isArray(toRecord(data.checks).checklist) ? (toRecord(data.checks).checklist as unknown[]).map(toRecord) : [];
      const passed = checkList.filter((item) => item.passed === true).length;
      setDrillMessage(`恢复演练 ${toText(data.id, "")} 已完成（${toText(data.status, "completed")}）：${passed}/${checkList.length || "—"} 项检查通过。演练不覆盖任何生产数据。`);
      toast.success("恢复演练记录已生成");
      drillsQuery.refresh(); backupsQuery.refresh();
    } catch (err) {
      setOpsError(toApiError(err).message || "恢复演练失败，请稍后重试。");
    } finally { setDrillBusy(null); }
  };

  const queryError = (error: ApiError | null, retry: () => void) => error ? <ErrorState error={error} compact onRetry={retry} /> : null;

  return (
    <PageStack>
      <PageHeader
        eyebrow="管理端"
        title="运行中心"
        description="查看采集、任务、投递、模型预算、团队使用、备份与脱敏审计。这里只展示可观测状态，不提供静默重发或覆盖生产数据的操作。"
        actions={<Button variant="secondary" size="sm" className="h-9" onClick={() => void refreshAll()}><RefreshCw className="size-3.5" aria-hidden="true" />刷新全部</Button>}
      />
      {opsError ? <InlineAlert variant="danger" title="运维操作未完成">{opsError}</InlineAlert> : null}
      {drillMessage ? <InlineAlert variant="success" title="恢复演练已完成">{drillMessage}</InlineAlert> : null}

      <section className="page-stack" aria-labelledby="ops-health-heading">
        <SectionHeading id="ops-health-heading" title="系统健康" meta={optionalText(health.checkedAt ?? health.checked_at) ? `检查于 ${fmtDateTime(health.checkedAt ?? health.checked_at)}` : "实时检查"} />
        {healthQuery.loading && !healthQuery.data ? <LoadingState label="正在检查系统健康…" rows={3} /> : healthQuery.error && !healthQuery.data ? <ErrorState error={healthQuery.error} onRetry={healthQuery.refresh} /> : (
          <Card size="compact" className="gap-4">
            <CardHeader className="flex flex-wrap items-center justify-between gap-2 px-4 sm:px-5">
              <div className="flex items-center gap-2"><span className="grid size-8 place-items-center rounded-full bg-primary/10 text-[var(--primary)]"><Activity className="size-4" aria-hidden="true" /></span><CardTitle as="h2" className="text-base font-semibold">运行状态</CardTitle></div>
              <StatusBadge tone={toneFor(health.status)} label={toText(health.status, "unknown") === "ok" ? "健康" : toText(health.status, "unknown") === "degraded" ? "降级运行" : toText(health.status, "未知")} />
            </CardHeader>
            <CardContent className="space-y-3 px-4 sm:px-5">
              {degradedReasons.length > 0 ? <InlineAlert variant="warning" title="降级原因">{degradedReasons.join("；")}</InlineAlert> : null}
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
                {[["数据库", "database"], ["Redis", "redis"], ["队列", "queue"], ["模型", "model"], ["备份", "backup"]].map(([label, key]) => {
                  const check = toRecord(checks[key]);
                  const status = toText(check.status, "unknown");
                  const extra = key === "queue" ? toText(check.counts ? `queued ${toText(toRecord(check.counts).queued, "0")} · running ${toText(toRecord(check.counts).running, "0")} · failed ${toText(toRecord(check.counts).failed, "0")}` : check.note) : key === "model" ? toText(check.currentModel ?? check.runtimeModel, "—") : key === "backup" ? (check.latestAt ? `最近 ${fmtDateTime(check.latestAt)}` : "尚无备份") : key === "database" ? toText(check.kind, "—") : toText(check.note, "—");
                  return <div key={key} className="rounded-xl border border-border bg-background/55 px-3 py-2.5"><div className="flex items-center justify-between gap-2"><span className="text-xs text-muted-foreground">{label}</span><StatusBadge tone={toneFor(status)} label={status} showIcon={false} /></div><p className="mt-1.5 break-words text-xs leading-5 text-foreground/80">{extra}</p></div>;
                })}
              </div>
              <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
                <div className="rounded-xl border border-border bg-card px-3.5 py-2.5"><p className="text-xs text-muted-foreground">来源总数 / 启用</p><p className="num mt-0.5 text-lg font-semibold text-foreground">{toText(sourcesHealth.total, "0")} / {toText(sourcesHealth.active, "0")}</p></div>
                <div className="rounded-xl border border-border bg-card px-3.5 py-2.5"><p className="text-xs text-muted-foreground">暂停 / 异常来源</p><p className="num mt-0.5 text-lg font-semibold text-foreground">{toText(sourcesHealth.paused, "0")} / {toText(sourcesHealth.error, "0")}</p></div>
                <div className="rounded-xl border border-border bg-card px-3.5 py-2.5"><p className="text-xs text-muted-foreground">任务状态</p><p className="num mt-0.5 text-sm text-foreground/85">排队 {toText(jobCounts.queued, "0")} · 运行 {toText(jobCounts.running, "0")} · 失败 {toText(jobCounts.failed, "0")}</p></div>
                <div className="rounded-xl border border-border bg-card px-3.5 py-2.5"><p className="text-xs text-muted-foreground">待审 / 开放任务</p><p className="num mt-0.5 text-sm text-foreground/85">{toText(counts.reviewsPending, "0")} / {toText(counts.openTasks, "0")}</p></div>
              </div>
              {gaps.length > 0 ? <div><p className="mb-1.5 text-sm font-semibold text-foreground">来源缺口</p><ul className="space-y-1">{gaps.map((gap, index) => <li key={toText(gap.id, String(index))} className="rounded-lg border border-[color-mix(in_oklab,var(--warning)_25%,var(--border))] bg-[color-mix(in_oklab,var(--warning)_6%,var(--card))] px-3 py-2 text-xs leading-5 text-foreground/85">{toText(gap.name, "来源")} · {toText(gap.state, "—")} · {toText(gap.lastError ?? gap.last_error, "暂无错误信息")}</li>)}</ul></div> : null}
              {healthErrors.length > 0 ? <details className="text-xs"><summary className="cursor-pointer text-muted-foreground hover:text-foreground">最近失败任务（{healthErrors.length}）</summary><ul className="mt-1.5 space-y-1">{healthErrors.map((item, index) => <li key={toText(item.id, String(index))} className="text-foreground/80">{fmtDateTime(item.at)} · {toText(item.kind, "job")} · {toText(item.error, "失败")}</li>)}</ul></details> : null}
            </CardContent>
          </Card>
        )}
      </section>

      <section className="page-stack" aria-labelledby="ops-metrics-heading">
        <SectionHeading
          id="ops-metrics-heading"
          title="系统指标"
          meta={
            summaryDegraded || metricsGeneratedAt ? (
              <>
                {summaryDegraded ? (
                  <StatusBadge tone="warning" label="降级运行" showIcon={false} />
                ) : null}
                {metricsGeneratedAt ? (
                  <span className="num">更新于 {fmtDateTime(metricsGeneratedAt)}</span>
                ) : null}
              </>
            ) : undefined
          }
          action={
            <a
              href="/api/v1/ops/metrics/prometheus"
              target="_blank"
              rel="noopener noreferrer"
              className="link inline-flex items-center gap-1 text-sm"
            >
              Prometheus 指标
              <ExternalLink className="size-3.5" aria-hidden="true" />
            </a>
          }
        />
        {metricsQuery.loading && !metricsQuery.data ? (
          <LoadingState label="正在读取系统指标…" rows={3} />
        ) : metricsQuery.error && !metricsQuery.data ? (
          <ErrorState error={metricsQuery.error} compact onRetry={metricsQuery.refresh} />
        ) : metricsQuery.error ? (
          <InlineAlert variant="warning" title="刷新失败，显示的是上次内容">
            {metricsQuery.error.message}
          </InlineAlert>
        ) : metricsQuery.data ? (
          <Card size="compact" className="gap-3">
            <CardContent className="space-y-3 px-4 pt-1 sm:px-5">
              {summaryDegraded ? (
                <InlineAlert variant="warning" title="系统存在降级项">
                  {summaryDegradedReasons.length > 0
                    ? summaryDegradedReasons.join("；")
                    : summaryBudgetPaused
                      ? "模型预算已用尽，非必要分析已暂停。"
                      : summaryBudgetWarning
                        ? "模型预算已超过 80% 告警线。"
                        : "部分依赖处于降级状态。"}
                </InlineAlert>
              ) : null}
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
                {summaryMetricsTiles.map((tile) => (
                  <div
                    key={tile.label}
                    className="rounded-xl border border-border bg-background/55 px-3 py-2.5"
                  >
                    <p className="text-xs text-muted-foreground">{tile.label}</p>
                    <p className="num mt-0.5 break-words text-lg font-semibold leading-7 text-foreground">
                      {tile.value}
                    </p>
                    {tile.detail ? (
                      <p className="num mt-0.5 text-[11px] leading-4 text-muted-foreground">
                        {tile.detail}
                      </p>
                    ) : null}
                  </div>
                ))}
              </div>
            </CardContent>
          </Card>
        ) : (
          <p className="rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted-foreground">
            暂无系统指标。
          </p>
        )}
      </section>

      <OpsDeliveriesPanel
        refreshKey={deliveryRefreshKey}
        onChanged={() => {
          metricsQuery.refresh();
          healthQuery.refresh();
        }}
      />

      <div className="grid gap-5 lg:grid-cols-2">
        <section className="page-stack" aria-labelledby="ops-budget-heading">
          <SectionHeading id="ops-budget-heading" title="模型成本与预算" meta="80% 告警 · 100% 暂停非必要分析" />
          {usageQuery.loading && !usageQuery.data ? <LoadingState label="正在读取用量…" rows={3} /> : usageQuery.error && !usageQuery.data ? <ErrorState error={usageQuery.error} compact onRetry={usageQuery.refresh} /> : (
            <Card size="compact" className="gap-3">
              <CardContent className="space-y-3 px-4 pt-1">
                {budgetWarning ? <InlineAlert variant={budgetPaused ? "danger" : "warning"} title={budgetPaused ? "模型预算已用尽（≥100%）" : "模型预算已超过 80% 告警线"}>{budgetPaused ? "非必要智能分析已暂停；关键词检索与人工报告继续可用。" : "接近预算上限；达到 100% 后将暂停非必要分析。"}</InlineAlert> : null}
                <div>
                  <div className="flex flex-wrap items-baseline justify-between gap-2"><p className="num text-sm font-semibold text-foreground">${fmtNumber(budgetUsed, "0")} / ${fmtNumber(budgetLimit, "0")}</p><p className={cn("num text-xs", budgetPaused ? "text-destructive" : budgetWarning ? "text-[var(--warning)]" : "text-muted-foreground")}>已使用 {fmtRatio(budgetRatio, 1)}</p></div>
                  <div className="relative mt-2 h-2.5 overflow-hidden rounded-full bg-muted" role="progressbar" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.min(100, Math.round(budgetRatio * 100))} aria-label="模型预算使用进度">
                    <div className={cn("h-full rounded-full transition-[width]", budgetPaused ? "bg-destructive" : budgetWarning ? "bg-[var(--warning)]" : "bg-primary")} style={{ width: `${Math.min(100, Math.max(0, budgetRatio * 100))}%` }} />
                    <span aria-hidden="true" className="absolute inset-y-0 left-[80%] w-px bg-background/80" />
                  </div>
                  <div className="mt-1 flex justify-between text-[11px] text-muted-foreground"><span>0%</span><span>80% 告警</span><span>100%</span></div>
                </div>
                <div className="grid grid-cols-3 gap-2 text-sm">
                  <div className="rounded-xl border border-border bg-background/55 px-3 py-2.5"><p className="text-xs text-muted-foreground">调用次数</p><p className="num mt-0.5 font-semibold text-foreground">{toText(totals.calls, "0")}</p></div>
                  <div className="rounded-xl border border-border bg-background/55 px-3 py-2.5"><p className="text-xs text-muted-foreground">输入 Tokens</p><p className="num mt-0.5 font-semibold text-foreground">{fmtNumber(totals.tokensIn, "0")}</p></div>
                  <div className="rounded-xl border border-border bg-background/55 px-3 py-2.5"><p className="text-xs text-muted-foreground">输出 Tokens</p><p className="num mt-0.5 font-semibold text-foreground">{fmtNumber(totals.tokensOut, "0")}</p></div>
                </div>
                {byTask.length > 0 ? <div className="table-wrap"><table className="data-table"><thead><tr><th>任务类型</th><th>调用</th><th>输入 Tokens</th><th>输出 Tokens</th><th>成本（USD）</th></tr></thead><tbody>{byTask.map((row, index) => <tr key={toText(row.task, String(index))}><td>{toText(row.task, "—")}</td><td className="num">{fmtNumber(row.calls, "0")}</td><td className="num">{fmtNumber(row.tokensIn, "0")}</td><td className="num">{fmtNumber(row.tokensOut, "0")}</td><td className="num">${fmtNumber(row.costUsd, "0")}</td></tr>)}</tbody></table></div> : <p className="text-xs text-muted-foreground">暂无模型调用记录（可能正在使用离线规则）。</p>}
              </CardContent>
            </Card>
          )}
        </section>

        <section className="page-stack" aria-labelledby="ops-team-heading">
          <SectionHeading id="ops-team-heading" title="投递与团队使用" meta="小团队统计隐藏" />
          {metricsQuery.loading && !metricsQuery.data ? <LoadingState label="正在读取运营指标…" rows={3} /> : metricsQuery.error && !metricsQuery.data ? <ErrorState error={metricsQuery.error} compact onRetry={metricsQuery.refresh} /> : (
            <>
              <Card size="compact" className="gap-3">
                <CardContent className="space-y-2.5 px-4 pt-1">
                  <p className="text-sm font-semibold text-foreground">投递状态</p>
                  {Object.keys(deliveries).length === 0 ? <p className="text-xs text-muted-foreground">暂无投递记录。</p> : <div className="flex flex-wrap gap-1.5">{Object.entries(deliveries).map(([state, count]) => <span key={state} className={cn("chip", ["dead", "failed"].includes(state) && Number(count) > 0 && "border-destructive/35 text-destructive", state === "unknown" && Number(count) > 0 && "text-[var(--warning)]")}>{DELIVERY_STATE_LABELS[state] ?? state}：{String(count)}</span>)}</div>}
                  <p className="text-xs leading-5 text-muted-foreground">结果未知（unknown）表示渠道已接收但回执无法确认，不会自动盲重发；可在上方「投递重试」处理其他失败项。</p>
                </CardContent>
              </Card>
              <Card size="compact" className="gap-3">
                <CardContent className="space-y-2.5 px-4 pt-1">
                  <p className="text-sm font-semibold text-foreground">团队使用统计（仅按团队聚合，不做员工阅读排名）</p>
                  {teams.length === 0 ? <p className="text-xs text-muted-foreground">暂无团队范围或统计。</p> : (
                    <div className="space-y-2">
                      {teams.map((team, index) => {
                        const hidden = Boolean(team.hidden);
                        const teamUsage = toRecord(team.usage);
                        return (
                          <div key={toText(team.scopeId ?? team.scope_id, String(index))} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-border bg-background/55 px-3 py-2.5 text-sm">
                            <div><p className="font-medium text-foreground">{toText(team.name, "团队")}</p><p className="num mt-0.5 text-xs text-muted-foreground">{toText(team.memberCount ?? team.member_count, "—")} 名成员</p></div>
                            {hidden ? <StatusBadge tone="neutral" label="统计已隐藏（<5 人）" showIcon={false} /> : <span className="num text-xs text-muted-foreground">{toText(teamUsage.calls, "0")} 次调用 · ${fmtNumber(teamUsage.costUsd, "0")} · {toText(team.message, "")}</span>}
                          </div>
                        );
                      })}
                    </div>
                  )}
                  <p className="text-xs text-muted-foreground">团队成员少于 5 人时隐藏使用统计；仅聚合团队范围，不提供个人使用排名。</p>
                </CardContent>
              </Card>
            </>
          )}
        </section>
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <section className="page-stack" aria-labelledby="ops-jobs-heading">
          <SectionHeading id="ops-jobs-heading" title="后台任务" meta={`${jobs.length} 条`} action={<Button variant="ghost" size="sm" onClick={jobsQuery.refresh}>刷新</Button>} />
          {jobsQuery.loading && !jobsQuery.data ? <LoadingState label="正在读取任务…" rows={3} /> : jobsQuery.error && !jobsQuery.data ? <ErrorState error={jobsQuery.error} compact onRetry={jobsQuery.refresh} /> : jobs.length === 0 ? <p className="rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted-foreground">暂无后台任务记录。</p> : (
            <Card size="compact" className="gap-0 py-1">
              <CardContent className="max-h-[360px] divide-y divide-border overflow-y-auto px-4">
                {jobs.map((job, index) => (
                  <div key={toText(job.id, `job-${index}`)} className="py-3">
                    <div className="flex flex-wrap items-center justify-between gap-2"><p className="text-sm font-medium text-foreground">{toText(job.kind, "任务")}</p><StatusBadge kind="job" value={job.status} /></div>
                    <p className="num mt-1 text-xs text-muted-foreground">{fmtDateTime(job.createdAt ?? job.created_at)} · {toText(job.progress, "无进度信息")}{job.error ? ` · ${toText(job.error)}` : ""}</p>
                  </div>
                ))}
              </CardContent>
            </Card>
          )}
        </section>

        <section className="page-stack" aria-labelledby="ops-backup-heading">
          <SectionHeading id="ops-backup-heading" title="备份与恢复演练" meta={`${backups.length} 份备份 · ${drills.length} 次演练`} action={<Button size="sm" onClick={() => void createBackup()} disabled={backupBusy}><DatabaseBackup className="size-3.5" aria-hidden="true" />{backupBusy ? "正在创建…" : "新建备份"}</Button>} />
          {backupsQuery.loading && !backupsQuery.data ? <LoadingState label="正在读取备份…" rows={3} /> : backupsQuery.error && !backupsQuery.data ? <ErrorState error={backupsQuery.error} compact onRetry={backupsQuery.refresh} /> : (
            <Card size="compact" className="gap-0 py-1">
              <CardContent className="divide-y divide-border px-4">
                {backups.length === 0 ? <p className="py-4 text-sm text-muted-foreground">还没有备份记录。点击「新建备份」创建逻辑备份清单；生产完整备份由部署环境执行。</p> : backups.map((backup, index) => {
                  const id = toText(backup.id, `backup-${index}`);
                  return (
                    <div key={id} className="flex flex-wrap items-start justify-between gap-2 py-3">
                      <div className="min-w-0"><div className="flex flex-wrap items-center gap-2"><p className="truncate text-sm font-medium text-foreground">{toText(backup.filename, "未命名备份")}</p><StatusBadge kind="backup" value={backup.status} /></div><p className="num mt-1 text-xs text-muted-foreground">{fmtDateTime(backup.createdAt ?? backup.created_at)} · {fmtBytes(backup.sizeBytes ?? backup.size_bytes)} · {toText(backup.checksum, "无校验值")}</p></div>
                      <Button variant="secondary" size="sm" onClick={() => void runDrill(id)} disabled={drillBusy !== null}><RotateCcw className="size-3.5" aria-hidden="true" />{drillBusy === id ? "演练中…" : "恢复演练"}</Button>
                    </div>
                  );
                })}
                <div className="flex flex-wrap items-center justify-between gap-2 py-3"><p className="text-xs leading-5 text-muted-foreground">默认恢复演练针对最新备份；仅记录检查结果，不覆盖生产数据。</p><Button variant="ghost" size="sm" onClick={() => void runDrill()} disabled={drillBusy !== null}><RotateCcw className="size-3.5" aria-hidden="true" />{drillBusy === "latest" ? "正在演练…" : "演练最新备份"}</Button></div>
              </CardContent>
            </Card>
          )}
          {drillsQuery.loading && !drillsQuery.data ? <LoadingState label="正在读取演练记录…" rows={2} /> : drillsQuery.error && !drillsQuery.data ? <ErrorState error={drillsQuery.error} compact onRetry={drillsQuery.refresh} /> : drills.length > 0 ? (
            <Card size="compact" className="gap-0 py-1">
              <CardContent className="divide-y divide-border px-4">
                {drills.slice(0, 6).map((drill, index) => {
                  const checkList = Array.isArray(toRecord(drill.checks).checklist) ? (toRecord(drill.checks).checklist as unknown[]).map(toRecord) : [];
                  const passed = checkList.filter((item) => item.passed === true).length;
                  return <div key={toText(drill.id, `drill-${index}`)} className="py-2.5"><div className="flex flex-wrap items-center justify-between gap-2"><p className="text-sm font-medium text-foreground">演练 {toText(drill.id, "—")} · 备份 {toText(drill.backupId ?? drill.backup_id, "—")}</p><StatusBadge tone={toneFor(drill.status)} label={toText(drill.status, "—")} showIcon={false} /></div><p className="num mt-1 text-xs text-muted-foreground">{fmtDateTime(drill.finishedAt ?? drill.finished_at ?? drill.createdAt)} · {passed}/{checkList.length || "—"} 项检查通过 · 不覆盖生产数据</p></div>;
                })}
              </CardContent>
            </Card>
          ) : null}
        </section>
      </div>

      <section className="page-stack" aria-labelledby="ops-audit-heading">
        <SectionHeading id="ops-audit-heading" title="审计日志" meta={`${audits.length} 条 · 已脱敏`} />
        <Toolbar>
          <form onSubmit={applyAuditFilters} className="flex w-full flex-wrap items-end gap-2">
            <FormField label="操作（action）" htmlFor="audit-action" className="min-w-[130px] flex-1"><Input id="audit-action" value={draftFilters.action} onChange={(value) => setDraftFilters((current) => ({ ...current, action: value }))} placeholder="例如 report.publish" /></FormField>
            <FormField label="对象类型" htmlFor="audit-object" className="min-w-[110px] flex-1"><Input id="audit-object" value={draftFilters.objectType} onChange={(value) => setDraftFilters((current) => ({ ...current, objectType: value }))} placeholder="例如 event" /></FormField>
            <FormField label="操作者 ID" htmlFor="audit-actor" className="min-w-[110px] flex-1"><Input id="audit-actor" value={draftFilters.actorId} onChange={(value) => setDraftFilters((current) => ({ ...current, actorId: value }))} placeholder="usr_xxx" /></FormField>
            <FormField label="开始日期" htmlFor="audit-from" className="w-[150px]"><input id="audit-from" type="date" className="native-field" value={draftFilters.dateFrom} onChange={(event) => setDraftFilters((current) => ({ ...current, dateFrom: event.target.value }))} /></FormField>
            <FormField label="结束日期" htmlFor="audit-to" className="w-[150px]"><input id="audit-to" type="date" className="native-field" value={draftFilters.dateTo} onChange={(event) => setDraftFilters((current) => ({ ...current, dateTo: event.target.value }))} /></FormField>
            <Button type="submit" size="sm" className="h-10"><Search className="size-3.5" aria-hidden="true" />筛选</Button>
            <Button variant="ghost" size="sm" type="button" className="h-10" onClick={() => { const empty = { action: "", objectType: "", actorId: "", dateFrom: "", dateTo: "" }; setDraftFilters(empty); setFilters(empty); setAuditVersion((value) => value + 1); }}>清除</Button>
          </form>
        </Toolbar>
        <p className="text-xs leading-5 text-muted-foreground">审计默认不包含正文、密钥、完整 Webhook 或私人提问；此处显示的 diff 已由服务端脱敏。</p>
        {auditQuery.loading && !auditQuery.data ? <LoadingState label="正在读取审计日志…" rows={4} /> : auditQuery.error && !auditQuery.data ? <ErrorState error={auditQuery.error} onRetry={auditQuery.refresh} /> : audits.length === 0 ? <EmptyState title="当前条件没有审计记录" description="调整筛选条件或等待系统产生操作记录。" /> : (
          <Card size="compact" className="gap-0 py-1">
            <CardContent className="divide-y divide-border px-4 sm:px-5">
              {audits.map((entry, index) => (
                <div key={toText(entry.id, `audit-${index}`)} className="py-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2"><p className="text-sm font-semibold text-foreground">{toText(entry.action, "操作")}</p><span className="num text-xs text-muted-foreground">{fmtDateTime(entry.createdAt ?? entry.created_at)}</span></div>
                  <p className="mt-1 text-xs leading-5 text-muted-foreground">操作者：{toText(entry.actorDisplayName ?? entry.actorEmail ?? entry.actorId ?? entry.actor_id, "系统")}{optionalText(entry.actorEmail) ? `（${toText(entry.actorEmail)}）` : ""} · 对象：{toText(entry.objectType ?? entry.object_type, "—")} / {toText(entry.objectId ?? entry.object_id, "—")} · 结果：{toText(entry.result, "—")}{entry.traceId || entry.trace_id ? ` · 追踪 ${toText(entry.traceId ?? entry.trace_id)}` : ""}</p>
                  <details className="mt-1.5 text-xs"><summary className="cursor-pointer text-muted-foreground hover:text-foreground">查看脱敏差异</summary><pre className="mt-1.5 max-h-48 overflow-auto rounded-lg border border-border bg-background/60 p-2.5 font-mono text-[11px] leading-5 whitespace-pre-wrap break-words text-foreground/80">{pretty(entry.diff)}</pre></details>
                </div>
              ))}
            </CardContent>
          </Card>
        )}
      </section>
      <p className="text-xs text-muted-foreground">审计与用量为只读视图；角色权限与凭据在系统设置或部署环境中管理。回到 <Link href="/today" className="link">今日工作台</Link>。</p>
    </PageStack>
  );
}
