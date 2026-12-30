"use client";

import { useMemo, useState } from "react";
import { Download } from "lucide-react";
import { Card, CardContent, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { ErrorState, InlineAlert, LoadingState } from "@/components/ui/feedback";
import { SectionHeading } from "@/components/ui/page";
import { downloadFile, toApiError, withQuery } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { listOf, optionalText, toText, type AnyRecord } from "@/lib/normalize";
import {
  REPORT_EXPORT_EXTENSIONS,
  REPORT_EXPORT_FORMAT_LABELS,
  type ReportExportFormat,
} from "@/lib/reports";
import { cn } from "@/lib/ui";

function formatKey(value: unknown): ReportExportFormat | null {
  const key = toText(value).toLowerCase();
  return key === "markdown" || key === "csv" || key === "html" || key === "pdf" ? key : null;
}

export function ReportExportsPanel({
  selectedId,
  editionId,
  refreshKey,
}: {
  selectedId: string | null;
  editionId?: string | null;
  refreshKey: number;
}) {
  const [scopeMode, setScopeMode] = useState<"current" | "all">("current");
  const [busyId, setBusyId] = useState<string | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);

  const path = useMemo(() => {
    if (scopeMode === "current") {
      return editionId ? withQuery("/exports", { editionId, limit: 50 }) : null;
    }
    return withQuery("/exports", { limit: 50 });
  }, [scopeMode, editionId]);
  const exportsQuery = useApi<unknown>(path, { refreshKey });
  const exports = useMemo(() => listOf(exportsQuery.data), [exportsQuery.data]);

  const downloadExport = async (entry: AnyRecord) => {
    const id = toText(entry.id);
    if (!id || busyId) return;
    setDownloadError(null);
    setBusyId(id);
    const format = formatKey(entry.format);
    const fallback = optionalText(entry.fileName ?? entry.filename)
      ?? `report-${selectedId ?? "export"}-${format ?? "export"}.${format ? REPORT_EXPORT_EXTENSIONS[format] : "bin"}`;
    try {
      await downloadFile(`/exports/${encodeURIComponent(id)}/download`, fallback);
      toast.success("导出文件已下载");
    } catch (err) {
      setDownloadError(toApiError(err).message || "下载导出文件失败，请稍后重试。");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section className="page-stack" aria-labelledby="report-exports">
      <SectionHeading
        id="report-exports"
        title="导出历史"
        meta={exportsQuery.data ? `${exports.length} 条` : undefined}
        action={
          <div
            className="inline-flex rounded-full border border-border bg-background/50 p-0.5"
            role="group"
            aria-label="导出记录范围"
          >
            <button
              type="button"
              aria-pressed={scopeMode === "current"}
              disabled={!editionId}
              onClick={() => setScopeMode("current")}
              className={cn(
                "h-7 rounded-full px-3 text-xs font-medium transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:opacity-50",
                scopeMode === "current"
                  ? "bg-card text-foreground shadow-sm"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              当前版本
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
      {downloadError ? (
        <InlineAlert variant="danger" title="导出文件未下载">{downloadError}</InlineAlert>
      ) : null}
      {scopeMode === "current" && !editionId ? (
        <p className="rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted-foreground">
          选择报告后查看该版本的导出记录，或切换为「全部」。
        </p>
      ) : exportsQuery.loading && !exportsQuery.data ? (
        <LoadingState label="正在读取导出记录…" rows={2} />
      ) : exportsQuery.error && !exportsQuery.data ? (
        <ErrorState error={exportsQuery.error} compact onRetry={exportsQuery.refresh} />
      ) : exportsQuery.error ? (
        <InlineAlert variant="warning" title="刷新失败，显示的是上次内容">
          {exportsQuery.error.message}
        </InlineAlert>
      ) : null}
      {!exportsQuery.loading && !exportsQuery.error && exportsQuery.data && exports.length === 0 ? (
        <p className="rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted-foreground">
          当前范围暂无导出记录。
        </p>
      ) : null}
      {exports.length > 0 ? (
        <Card size="compact" className="gap-0 py-1">
          <CardContent className="divide-y divide-border px-4 sm:px-5">
            {exports.map((entry, index) => {
              const id = toText(entry.id, `export-${index}`);
              const format = formatKey(entry.format);
              const fileName = toText(
                entry.fileName ?? entry.filename,
                `报告导出文件${format ? `.${REPORT_EXPORT_EXTENSIONS[format]}` : ""}`,
              );
              const watermark = optionalText(entry.watermark);
              const creator = optionalText(entry.createdById ?? entry.created_by_id ?? entry.userId ?? entry.user_id);
              return (
                <div key={id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                  <div className="min-w-0 flex-1 space-y-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <span className="chip">{format ? REPORT_EXPORT_FORMAT_LABELS[format] : toText(entry.format, "导出")}</span>
                      <p className="break-all text-sm font-medium text-foreground">{fileName}</p>
                    </div>
                    <p className="num text-xs leading-5 text-muted-foreground">
                      {fmtDateTime(entry.createdAt ?? entry.created_at)} · 导出人 {creator ?? "—"}
                    </p>
                    {watermark ? (
                      <p className="break-all font-mono text-[11px] leading-5 text-muted-foreground">
                        水印：{watermark}
                      </p>
                    ) : null}
                  </div>
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => void downloadExport(entry)}
                    disabled={Boolean(busyId)}
                  >
                    <Download className="size-3.5" aria-hidden="true" />
                    {busyId === id ? "正在下载…" : "下载"}
                  </Button>
                </div>
              );
            })}
          </CardContent>
        </Card>
      ) : null}
    </section>
  );
}
