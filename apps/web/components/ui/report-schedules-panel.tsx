"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Play, Plus, Trash2 } from "lucide-react";
import { Card, CardContent, Switch, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect, FormField } from "@/components/ui/form";
import { SectionHeading } from "@/components/ui/page";
import { ApiError, del, fieldError, patch, post, toApiError, withQuery } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { listOf, optionalText, toText, type AnyRecord } from "@/lib/normalize";
import {
  REPORT_CADENCE_OPTIONS,
  reportCadenceLabel,
  reportTimezonesWith,
} from "@/lib/reports";
import { cn } from "@/lib/ui";

export function ReportSchedulesPanel({
  selectedId,
  selectedTitle,
  reports,
  refreshKey,
  onReportChanged,
}: {
  selectedId: string | null;
  selectedTitle?: string;
  reports: AnyRecord[];
  refreshKey: number;
  onReportChanged: () => void | Promise<void>;
}) {
  const [scopeMode, setScopeMode] = useState<"current" | "all">("current");
  const [scheduleReportId, setScheduleReportId] = useState(selectedId ?? "");
  const [cadence, setCadence] = useState("weekly");
  const [timezone, setTimezone] = useState("Asia/Shanghai");
  const [nextRun, setNextRun] = useState("");
  const [formBusy, setFormBusy] = useState(false);
  const [rowBusy, setRowBusy] = useState<string | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<AnyRecord | null>(null);
  const [deleting, setDeleting] = useState(false);

  useEffect(() => {
    setScheduleReportId(selectedId ?? "");
  }, [selectedId]);

  const listPath = useMemo(() => {
    if (scopeMode === "current") {
      return selectedId ? withQuery("/schedules", { reportId: selectedId }) : null;
    }
    return "/schedules";
  }, [scopeMode, selectedId]);
  const schedulesQuery = useApi<unknown>(listPath, { refreshKey });
  const schedules = useMemo(() => listOf(schedulesQuery.data), [schedulesQuery.data]);

  const reportOptions = useMemo(() => {
    const options = reports
      .map((report, index) => ({
        value: toText(report.id, `report-${index}`),
        label: toText(report.title, "未命名报告"),
      }))
      .filter((option) => option.value);
    if (selectedId && !options.some((option) => option.value === selectedId)) {
      options.unshift({ value: selectedId, label: selectedTitle || selectedId });
    }
    return options;
  }, [reports, selectedId, selectedTitle]);

  const existingReportId = reportOptions.some((option) => option.value === scheduleReportId)
    ? scheduleReportId
    : selectedId && reportOptions.some((option) => option.value === selectedId)
      ? selectedId
      : reportOptions[0]?.value ?? "";

  const reportTitleFor = (schedule: AnyRecord): string => {
    const direct = optionalText(schedule.reportTitle ?? schedule.report_title);
    if (direct) return direct;
    const reportId = optionalText(schedule.reportId ?? schedule.report_id);
    if (reportId === selectedId && selectedTitle) return selectedTitle;
    return (
      reports
        .map((report) => ({
          id: toText(report.id),
          title: toText(report.title, "未命名报告"),
        }))
        .find((report) => report.id === reportId)?.title ?? reportId ?? "未命名报告"
    );
  };

  const createSchedule = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    if (!existingReportId) {
      setError(new ApiError("请先选择一份报告", { status: 422, fieldErrors: { reportId: ["请选择报告"] } }));
      return;
    }
    let nextRunAt: string | undefined;
    if (nextRun) {
      const parsed = new Date(nextRun);
      if (Number.isNaN(parsed.getTime())) {
        setError(new ApiError("首次运行时间无效", { status: 422, fieldErrors: { nextRunAt: ["请输入有效时间"] } }));
        return;
      }
      nextRunAt = parsed.toISOString();
    }
    setFormBusy(true);
    try {
      await post("/schedules", {
        reportId: existingReportId,
        cadence,
        timezone,
        ...(nextRunAt ? { nextRunAt } : {}),
      });
      toast.success("定时计划已保存，未审批不会外发");
      setNextRun("");
      if (existingReportId !== selectedId) setScopeMode("all");
      schedulesQuery.refresh();
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setFormBusy(false);
    }
  };

  const toggleSchedule = async (schedule: AnyRecord, enabled: boolean) => {
    const id = toText(schedule.id);
    if (!id || rowBusy) return;
    setError(null);
    setRowBusy(id);
    try {
      await patch(`/schedules/${encodeURIComponent(id)}`, { enabled });
      toast.success(enabled ? "定时计划已启用" : "定时计划已停用");
      schedulesQuery.refresh();
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setRowBusy(null);
    }
  };

  const runSchedule = async (schedule: AnyRecord) => {
    const id = toText(schedule.id);
    if (!id || rowBusy) return;
    setError(null);
    setRowBusy(id);
    try {
      const response = await post<unknown>(`/schedules/${encodeURIComponent(id)}/run`, {});
      const data = response.data && typeof response.data === "object"
        ? (response.data as AnyRecord)
        : {};
      const created = data.created === true;
      const deduplicated = data.deduplicated === true || data.existingDraft === true;
      const note = optionalText(data.note);
      if (created) toast.success("已生成新的草稿版本");
      else if (deduplicated || note) toast.info(note || "当前周期已有草稿，未重复生成");
      else toast.success("定时计划已执行");
      schedulesQuery.refresh();
      await onReportChanged();
    } catch (err) {
      setError(toApiError(err));
    } finally {
      setRowBusy(null);
    }
  };

  const confirmDelete = async () => {
    const id = deleteTarget ? toText(deleteTarget.id) : "";
    if (!id || deleting) return;
    setDeleting(true);
    setError(null);
    try {
      await del(`/schedules/${encodeURIComponent(id)}`);
      toast.success("定时计划已删除");
      setDeleteTarget(null);
      schedulesQuery.refresh();
    } catch (err) {
      setError(toApiError(err));
      setDeleteTarget(null);
    } finally {
      setDeleting(false);
    }
  };

  return (
    <section className="page-stack" aria-labelledby="report-schedules">
      <SectionHeading
        id="report-schedules"
        title="定时计划"
        meta={schedulesQuery.data ? `${schedules.length} 项` : undefined}
        action={
          <div
            className="inline-flex rounded-full border border-border bg-background/50 p-0.5"
            role="group"
            aria-label="定时计划范围"
          >
            <button
              type="button"
              aria-pressed={scopeMode === "current"}
              disabled={!selectedId}
              onClick={() => setScopeMode("current")}
              className={cn(
                "h-7 rounded-full px-3 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:opacity-50",
                scopeMode === "current"
                  ? "bg-card text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              当前报告
            </button>
            <button
              type="button"
              aria-pressed={scopeMode === "all"}
              onClick={() => setScopeMode("all")}
              className={cn(
                "h-7 rounded-full px-3 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
                scopeMode === "all"
                  ? "bg-card text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              全部
            </button>
          </div>
        }
      />
      <Card size="compact" className="gap-3">
        <CardContent className="space-y-3 px-4 pt-1 sm:px-5">
          {error ? <InlineAlert variant="danger" title="定时计划未完成">{error.message}</InlineAlert> : null}
          <form onSubmit={createSchedule} className="space-y-2.5">
            <div className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-4">
              <FieldSelect
                label="定时报告"
                value={existingReportId}
                onValueChange={setScheduleReportId}
                options={reportOptions}
                placeholder="暂无可用报告"
                disabled={formBusy || reportOptions.length === 0}
                error={fieldError(error, "reportId", "report_id")}
              />
              <FieldSelect
                label="周期"
                value={cadence}
                onValueChange={setCadence}
                options={REPORT_CADENCE_OPTIONS}
                disabled={formBusy || reportOptions.length === 0}
                error={fieldError(error, "cadence")}
              />
              <FieldSelect
                label="时区"
                value={timezone}
                onValueChange={setTimezone}
                options={reportTimezonesWith(timezone)}
                disabled={formBusy || reportOptions.length === 0}
                error={fieldError(error, "timezone")}
              />
              <FormField label="首次运行（可选）" htmlFor="schedule-next" error={fieldError(error, "nextRunAt", "next_run_at")}>
                <input
                  id="schedule-next"
                  type="datetime-local"
                  className="native-field"
                  value={nextRun}
                  onChange={(event) => setNextRun(event.target.value)}
                  disabled={formBusy || reportOptions.length === 0}
                />
              </FormField>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-xs leading-5 text-muted-foreground">仅生成草稿，不会自动发布。</p>
              <Button type="submit" size="sm" disabled={formBusy || reportOptions.length === 0}>
                <Plus className="size-3.5" aria-hidden="true" />
                {formBusy ? "正在保存…" : "添加计划"}
              </Button>
            </div>
          </form>

          {schedulesQuery.loading && !schedulesQuery.data ? (
            <LoadingState label="正在读取定时计划…" rows={2} />
          ) : schedulesQuery.error && !schedulesQuery.data ? (
            <ErrorState error={schedulesQuery.error} compact onRetry={schedulesQuery.refresh} />
          ) : schedulesQuery.error ? (
            <InlineAlert variant="warning" title="刷新失败，显示的是上次内容">
              {schedulesQuery.error.message}
            </InlineAlert>
          ) : null}

          {schedules.length > 0 ? (
            <ul className="space-y-2 border-t border-border pt-3">
              {schedules.map((schedule, index) => {
                const id = toText(schedule.id, `schedule-${index}`);
                const enabled = schedule.enabled !== false;
                const busy = rowBusy !== null;
                const reportId = optionalText(schedule.reportId ?? schedule.report_id);
                const reportTitle = reportTitleFor(schedule);
                const windowKey = optionalText(schedule.windowKey ?? schedule.window_key);
                return (
                  <li key={id} className="rounded-xl border border-border bg-background/55 px-3.5 py-3">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <p className="text-sm font-medium text-foreground">{reportTitle}</p>
                          <StatusBadge
                            tone={enabled ? "success" : "neutral"}
                            label={enabled ? "已启用" : "已停用"}
                            showIcon={false}
                          />
                        </div>
                        <p className="text-xs leading-5 text-muted-foreground">
                          {reportCadenceLabel(schedule.cadence)} · {toText(schedule.timezone, "—")}
                          {reportId && scopeMode === "all" ? ` · 报告 ${reportId}` : ""}
                        </p>
                        <p className="num text-xs leading-5 text-muted-foreground">
                          下次 {fmtDateTime(schedule.nextRunAt ?? schedule.next_run_at)} · 上次{" "}
                          {fmtDateTime(schedule.lastRunAt ?? schedule.last_run_at)} · 窗口 {windowKey ?? "—"}
                        </p>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Switch
                          checked={enabled}
                          onCheckedChange={(next) => void toggleSchedule(schedule, next)}
                          disabled={busy}
                          ariaLabel={`${enabled ? "停用" : "启用"}「${reportTitle}」的定时计划`}
                        />
                        <Button
                          variant="secondary"
                          size="sm"
                          onClick={() => void runSchedule(schedule)}
                          disabled={busy}
                        >
                          <Play className="size-3.5" aria-hidden="true" />
                          生成草稿
                        </Button>
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label="删除定时计划"
                          title="删除计划"
                          className="text-muted-foreground hover:text-destructive"
                          onClick={() => setDeleteTarget(schedule)}
                          disabled={busy}
                        >
                          <Trash2 className="size-4" aria-hidden="true" />
                        </Button>
                      </div>
                    </div>
                  </li>
                );
              })}
            </ul>
          ) : !schedulesQuery.loading && !schedulesQuery.error ? (
            <p className="border-t border-border pt-3 text-xs text-muted-foreground">
              {scopeMode === "current" && !selectedId
                ? "选择报告后查看其定时计划。"
                : "当前范围还没有定时计划。"}
            </p>
          ) : null}
        </CardContent>
      </Card>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onClose={() => {
          if (!deleting) setDeleteTarget(null);
        }}
        onConfirm={() => void confirmDelete()}
        title="确认删除定时计划？"
        description={
          deleteTarget
            ? "删除后该计划不再自动生成草稿；已生成的报告及其版本不受影响。"
            : undefined
        }
        confirmLabel="删除计划"
        danger
        loading={deleting}
      />
    </section>
  );
}
