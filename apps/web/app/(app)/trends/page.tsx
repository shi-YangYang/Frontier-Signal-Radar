"use client";

import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import Link from "next/link";
import type { EChartsOption } from "echarts";
import { AlertTriangle, ArrowUpRight, Save, TrendingUp } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, CardHeader, CardTitle, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EChartsChart } from "@/components/echarts-chart";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { EventCard } from "@/components/ui/event-card";
import { FieldSelect, FormField, Input } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { post, toApiError, withQuery } from "@/lib/api";
import { fmtNumber, fmtRatio } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { normalizeEvents, optionalText, toRecord, toText, type AnyRecord } from "@/lib/normalize";
import {
  trendAccelerating,
  trendChangeText,
  trendCoverage,
  trendCurrent,
  trendGrowth,
  trendId,
  trendName,
  trendOrigins,
  trendPrevious,
  trendReason,
  trendRows,
  trendStatus,
  trendSufficient,
} from "@/lib/trends";
import { cn } from "@/lib/ui";

const WINDOW_OPTIONS = [
  { value: "7", label: "近 7 天" },
  { value: "30", label: "近 30 天" },
  { value: "90", label: "近 90 天" },
];

function hasRealId(row: AnyRecord): boolean {
  return Boolean(optionalText(row.id ?? row.themeId ?? row.theme_id ?? row.topicId ?? row.topic_id));
}

export default function TrendsPage() {
  const { scopeId, refresh: refreshSession } = useSession();
  const [windowValue, setWindowValue] = useState("7");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showSave, setShowSave] = useState(false);
  const [viewName, setViewName] = useState("");
  const [saveBusy, setSaveBusy] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const trendsQuery = useApi<unknown>(
    withQuery("/trends", { window: windowValue, scopeId: scopeId || undefined }),
  );
  const rows = useMemo(() => trendRows(trendsQuery.data), [trendsQuery.data]);
  const snapshotId = useMemo(() => {
    const root = toRecord(trendsQuery.data);
    return optionalText(root.snapshotId ?? root.snapshot_id ?? root.id) ?? "";
  }, [trendsQuery.data]);

  const ranked = useMemo(
    () =>
      [...rows].sort((a, b) => {
        const aOk = trendStatus(a) === "ok" || trendStatus(a) === "new";
        const bOk = trendStatus(b) === "ok" || trendStatus(b) === "new";
        if (aOk !== bOk) return aOk ? -1 : 1;
        if (aOk && bOk) return (trendGrowth(b) ?? -Infinity) - (trendGrowth(a) ?? -Infinity);
        return (trendCurrent(b) ?? 0) - (trendCurrent(a) ?? 0);
      }),
    [rows],
  );
  const sufficientRows = useMemo(
    () => ranked.filter((row) => trendSufficient(row) && (trendStatus(row) === "ok" || trendStatus(row) === "new")),
    [ranked],
  );
  const gapRows = useMemo(() => rows.filter((row) => !trendSufficient(row)), [rows]);
  const sampleRows = useMemo(
    () => rows.filter((row) => trendSufficient(row) && trendStatus(row) === "insufficient"),
    [rows],
  );

  useEffect(() => {
    if (selectedId && rows.some((row, index) => trendId(row, index) === selectedId)) return;
    if (rows.length === 0) return;
    const fromUrl = new URLSearchParams(window.location.search).get("theme");
    const match = fromUrl
      ? rows.find((row, index) => trendId(row, index) === fromUrl || trendName(row) === fromUrl)
      : null;
    const first = match ?? sufficientRows[0] ?? ranked[0];
    const firstIndex = first ? rows.indexOf(first) : 0;
    setSelectedId(trendId(first ?? rows[0], firstIndex));
  }, [rows, ranked, sufficientRows, selectedId]);

  const selectedRow = useMemo(
    () => rows.find((row, index) => trendId(row, index) === selectedId) ?? null,
    [rows, selectedId],
  );
  const selectedIndex = selectedRow ? rows.indexOf(selectedRow) : -1;
  const selectedName = selectedRow ? trendName(selectedRow) : "";
  const selectedReal = Boolean(selectedRow && snapshotId);
  const selectedHrefId = snapshotId;

  const themeEventsQuery = useApi<unknown>(
    selectedHrefId && selectedName
      ? withQuery(`/trends/${encodeURIComponent(selectedHrefId)}/events`, {
          theme: selectedName,
        })
      : null,
  );
  const themeEvents = useMemo(() => normalizeEvents(themeEventsQuery.data), [themeEventsQuery.data]);

  const chartRows = useMemo(
    () =>
      [...sufficientRows]
        .sort((a, b) => (trendCurrent(b) ?? 0) - (trendCurrent(a) ?? 0))
        .slice(0, 6)
        .reverse(),
    [sufficientRows],
  );

  const chartOption = useMemo<EChartsOption>(() => {
    const names = chartRows.map((row) => trendName(row));
    return {
      tooltip: { trigger: "axis", axisPointer: { type: "shadow" } },
      legend: { top: 0, data: ["当期事件", "上期事件", "当期覆盖率"] },
      grid: { left: 12, right: 14, top: 40, bottom: 8, containLabel: true },
      xAxis: { type: "category", data: names, axisTick: { show: false }, axisLabel: { interval: 0, width: 78, overflow: "break" } },
      yAxis: [
        { type: "value", name: "事件数", minInterval: 1, splitLine: { show: true } },
        { type: "value", name: "覆盖率", min: 0, max: 1, axisLabel: { formatter: (value: number) => `${Math.round(value * 100)}%` }, splitLine: { show: false } },
      ],
      series: [
        { name: "当期事件", type: "bar", barMaxWidth: 24, data: chartRows.map((row) => trendCurrent(row) ?? 0), itemStyle: { borderRadius: [4, 4, 0, 0] } },
        { name: "上期事件", type: "bar", barMaxWidth: 24, data: chartRows.map((row) => trendPrevious(row) ?? 0), itemStyle: { borderRadius: [4, 4, 0, 0] } },
        { name: "当期覆盖率", type: "line", yAxisIndex: 1, smooth: true, symbolSize: 6, data: chartRows.map((row) => trendCoverage(row) ?? 0) },
      ],
    };
  }, [chartRows]);

  const chartTable = useMemo(
    () => ({
      caption: "各主题当期与上期事件数、覆盖率；仅包含覆盖率达标且有可比较增幅的主题。",
      columns: [
        { key: "name", label: "主题" },
        { key: "current", label: "当期事件", align: "right" as const },
        { key: "previous", label: "上期事件", align: "right" as const },
        { key: "growth", label: "变化率", align: "right" as const },
        { key: "coverage", label: "覆盖率", align: "right" as const },
      ],
      rows: chartRows.map((row) => ({
        name: trendName(row),
        current: fmtNumber(trendCurrent(row)),
        previous: fmtNumber(trendPrevious(row)),
        growth: trendChangeText(row).text,
        coverage: fmtRatio(trendCoverage(row)),
      })),
    }),
    [chartRows],
  );

  const saveView = async (event: FormEvent) => {
    event.preventDefault();
    setSaveError(null);
    if (!viewName.trim()) {
      setSaveError("请填写视图名称");
      return;
    }
    setSaveBusy(true);
    try {
      await post("/views", {
        name: viewName.trim(),
        kind: "trends",
        query: { window: windowValue, scopeId: scopeId || undefined, themeId: selectedRow && selectedReal ? selectedHrefId : undefined },
      });
      toast.success("趋势视图已保存");
      setViewName("");
      setShowSave(false);
      await refreshSession();
    } catch (err) {
      setSaveError(toApiError(err).message || "保存视图失败。");
    } finally {
      setSaveBusy(false);
    }
  };

  return (
    <PageStack>
      <PageHeader
        eyebrow="研究"
        title="趋势雷达"
        description="按时间窗观察主题事件数量、独立出处与采集覆盖。变化率只描述观测变化，不代表预测。"
        actions={
          <>
            <div className="w-[120px]">
              <FieldSelect value={windowValue} onValueChange={(value) => { setWindowValue(value); setSelectedId(null); }} options={WINDOW_OPTIONS} ariaLabel="趋势时间窗" className="[&_button]:h-9 [&_button]:rounded-full [&_button]:bg-card [&_button]:text-xs" />
            </div>
            <Button variant="secondary" size="sm" className="h-9" onClick={() => setShowSave((value) => !value)}>
              <Save className="size-3.5" aria-hidden="true" />
              保存视图
            </Button>
          </>
        }
      />

      {showSave ? (
        <Card size="compact" className="gap-3">
          <CardContent className="px-4 pt-1 sm:px-5">
            <form onSubmit={saveView} className="flex flex-col gap-2 sm:flex-row sm:items-start">
              <div className="min-w-0 flex-1">
                <FormField label="视图名称" htmlFor="trend-view-name" error={saveError || undefined}>
                  <Input id="trend-view-name" value={viewName} onChange={setViewName} placeholder="例如：具身智能 7 日观察" disabled={saveBusy} />
                </FormField>
              </div>
              <div className="flex shrink-0 gap-2 sm:mt-6">
                <Button variant="secondary" size="sm" type="button" onClick={() => setShowSave(false)} disabled={saveBusy}>取消</Button>
                <Button size="sm" type="submit" disabled={saveBusy}>{saveBusy ? "正在保存…" : "保存"}</Button>
              </div>
            </form>
          </CardContent>
        </Card>
      ) : null}

      {trendsQuery.loading && !trendsQuery.data ? <LoadingState label="正在读取趋势快照…" rows={5} /> : trendsQuery.error && !trendsQuery.data ? (
        <ErrorState error={trendsQuery.error} title="趋势雷达暂时无法加载" onRetry={trendsQuery.refresh} />
      ) : rows.length === 0 ? (
        <EmptyState icon={TrendingUp} title="当前窗口暂无趋势数据" description="需要足够的事件与采集轮次才能计算趋势；可以切换更长时间窗，或等待下一次采集完成。" />
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <span className="chip border-primary/25 text-[var(--primary)]">观测变化，非预测</span>
            <span>窗口 {windowValue} 天</span>
            <span>· 可比主题 {sufficientRows.length} 个</span>
            {gapRows.length > 0 ? <span>· 数据缺口 {gapRows.length} 个（已移出增幅排名）</span> : null}
          </div>

          {gapRows.length > 0 ? (
            <InlineAlert variant="warning" title={`有 ${gapRows.length} 个主题覆盖率不足 80%`}>
              覆盖率不足的主题不显示增幅排名，也不参与「加速」判断；请结合数据缺口说明查看原始事件。
            </InlineAlert>
          ) : null}

          <Card size="compact" className="gap-3">
            <CardHeader className="flex flex-wrap items-center justify-between gap-2 px-4 sm:px-5">
              <CardTitle as="h2" className="text-base font-semibold">主题观察</CardTitle>
              <span className="text-xs text-muted-foreground">点击主题查看贡献事件 · 数据仅描述已观察变化</span>
            </CardHeader>
            <CardContent className="space-y-2 px-4 sm:px-5">
              {ranked.map((row, index) => {
                const id = trendId(row, index);
                const active = id === selectedId;
                const status = trendStatus(row);
                const change = trendChangeText(row);
                const coverage = trendCoverage(row);
                const accelerating = trendAccelerating(row) && status !== "coverage_gap" && status !== "insufficient";
                const origins = trendOrigins(row);
                const reason = trendReason(row);
                return (
                  <button
                    key={`${id}-${index}`}
                    type="button"
                    onClick={() => setSelectedId(id)}
                    aria-pressed={active}
                    className={cn(
                      "flex w-full flex-col gap-2 rounded-xl border px-3.5 py-3 text-left transition-colors sm:flex-row sm:items-center",
                      active ? "border-[color-mix(in_oklab,var(--primary)_50%,var(--border))] bg-primary/5" : "border-border bg-background/50 hover:border-border-strong",
                    )}
                  >
                    <div className="flex min-w-0 flex-1 items-start gap-2.5">
                      <span className="num mt-0.5 grid size-6 shrink-0 place-items-center rounded-full bg-muted text-xs font-semibold text-muted-foreground">
                        {status === "coverage_gap" ? "—" : status === "insufficient" ? "·" : index + 1}
                      </span>
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="text-sm font-semibold text-foreground">{trendName(row)}</span>
                          {accelerating ? <StatusBadge tone="info" label="加速" showIcon={false} /> : null}
                          {status === "coverage_gap" ? <StatusBadge tone="warning" label="覆盖不足" showIcon={false} /> : null}
                          {status === "insufficient" ? <StatusBadge tone="neutral" label="样本不足" showIcon={false} /> : null}
                        </div>
                        <p className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-xs text-muted-foreground">
                          <span className="num">当期 {fmtNumber(trendCurrent(row))}</span>
                          <span className="num">上期 {fmtNumber(trendPrevious(row))}</span>
                          <span className="num">独立出处 {fmtNumber(origins)}</span>
                          <span className="num">覆盖率 {fmtRatio(coverage)}</span>
                        </p>
                        {status === "coverage_gap" && reason ? <p className="mt-1 text-xs leading-5 text-[var(--warning)]">缺口说明：{reason}</p> : null}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-2 sm:flex-col sm:items-end">
                      <span className={cn("num text-sm font-semibold", change.tone === "up" ? "text-[var(--success)]" : change.tone === "down" ? "text-destructive" : "text-muted-foreground")}>
                        {status === "coverage_gap" || status === "insufficient" ? "不参与增幅排名" : change.text}
                      </span>
                      {active ? <span className="text-[11px] text-[var(--primary)]">正在查看事件</span> : null}
                    </div>
                  </button>
                );
              })}
              {sampleRows.length > 0 ? (
                <p className="pt-1 text-xs leading-5 text-muted-foreground">样本不足的主题（上期事件少于 5 条）不展示变化率。</p>
              ) : null}
            </CardContent>
          </Card>

          {chartRows.length > 0 ? (
            <Card size="compact" className="gap-3">
              <CardHeader className="flex flex-wrap items-center justify-between gap-2 px-4 sm:px-5">
                <CardTitle as="h2" className="text-base font-semibold">当期与上期对比</CardTitle>
                <span className="chip">观测变化，非预测</span>
              </CardHeader>
              <CardContent className="px-4 sm:px-5">
                <EChartsChart
                  option={chartOption}
                  table={chartTable}
                  height={300}
                  ariaLabel="各主题当期与上期事件数柱状图及覆盖率折线图"
                />
                <p className="mt-1 text-xs leading-5 text-muted-foreground">
                  图表仅展示覆盖率达标且有可比较增幅的主题；完整口径见下方数据表。数据为已观测变化，不是预测或成功概率。
                </p>
              </CardContent>
            </Card>
          ) : (
            <EmptyState title="当前覆盖率不足，暂不展示增幅排名" description="请先查看上方缺口说明，或等待来源采集恢复后重新计算。" />
          )}

          {selectedRow ? (
            <section className="space-y-3" aria-labelledby="trend-events-heading">
              <SectionHeading
                id="trend-events-heading"
                title={`「${selectedName}」贡献事件`}
                meta={`${themeEvents.length} 条`}
                action={
                  <div className="flex flex-wrap items-center gap-2">
                    <Link href={`/search?q=${encodeURIComponent(selectedName)}`} className="link inline-flex items-center gap-1 text-sm">
                      搜索相关事件
                      <ArrowUpRight className="size-3.5" aria-hidden="true" />
                    </Link>
                  </div>
                }
              />
              {!selectedReal ? (
                <p className="rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted-foreground">该主题缺少可下钻标识，请在趋势数据生成后重试。</p>
              ) : themeEventsQuery.loading && !themeEventsQuery.data ? (
                <LoadingState label="正在读取贡献事件…" rows={3} />
              ) : themeEventsQuery.error && !themeEventsQuery.data ? (
                <ErrorState error={themeEventsQuery.error} compact onRetry={themeEventsQuery.refresh} />
              ) : themeEvents.length === 0 ? (
                <EmptyState title="当前窗口没有可展示的贡献事件" description="事件可能尚未完成归并或核验，请切换窗口或稍后重试。" />
              ) : (
                <div className="space-y-2.5">
                  {themeEvents.slice(0, 8).map((event) => <EventCard key={event.id} event={event} />)}
                </div>
              )}
            </section>
          ) : null}
        </>
      )}
    </PageStack>
  );
}
