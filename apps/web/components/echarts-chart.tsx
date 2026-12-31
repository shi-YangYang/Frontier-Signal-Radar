"use client";

import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useTheme } from "next-themes";
import type { EChartsOption } from "echarts";
import { AlertTriangle, LoaderCircle } from "lucide-react";
import { cn } from "@/lib/ui";

export type ChartTableColumn = {
  key: string;
  label: string;
  align?: "left" | "right";
};

export type ChartTable = {
  caption?: string;
  columns: ChartTableColumn[];
  rows: Array<Record<string, ReactNode>>;
};

type Palette = {
  text: string;
  grid: string;
  background: string;
  card: string;
  series: string;
  series2: string;
  warning: string;
  border: string;
};

function readPalette(): Palette {
  if (typeof window === "undefined") {
    return {
      text: "#526277",
      grid: "#e1e7ef",
      background: "#ffffff",
      card: "#ffffff",
      series: "#0958c7",
      series2: "#0b9b86",
      warning: "#bf720f",
      border: "#dce3ec",
    };
  }
  const styles = getComputedStyle(document.documentElement);
  const read = (name: string, fallback: string) => styles.getPropertyValue(name).trim() || fallback;
  return {
    text: read("--chart-text", "#526277"),
    grid: read("--chart-grid", "#e1e7ef"),
    background: read("--card", "#ffffff"),
    card: read("--card", "#ffffff"),
    series: read("--chart-series", "#0958c7"),
    series2: read("--chart-series-2", "#0b9b86"),
    warning: read("--chart-warning", "#bf720f"),
    border: read("--border", "#dce3ec"),
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function themeAxis(axis: unknown, palette: Palette): unknown {
  if (Array.isArray(axis)) return axis.map((item) => themeAxis(item, palette));
  if (!isRecord(axis)) return axis;
  const existingLabel = isRecord(axis.axisLabel) ? axis.axisLabel : {};
  const existingLine = isRecord(axis.axisLine) ? axis.axisLine : {};
  const existingLineStyle = isRecord(existingLine.lineStyle) ? existingLine.lineStyle : {};
  const existingSplit = isRecord(axis.splitLine) ? axis.splitLine : {};
  const existingSplitStyle = isRecord(existingSplit.lineStyle) ? existingSplit.lineStyle : {};
  return {
    ...axis,
    axisLabel: { color: palette.text, ...existingLabel },
    axisLine: { ...existingLine, lineStyle: { color: palette.grid, ...existingLineStyle } },
    splitLine: { ...existingSplit, lineStyle: { color: palette.grid, opacity: 0.75, ...existingSplitStyle } },
  };
}

function applyTheme(option: EChartsOption, palette: Palette): EChartsOption {
  const record = option as Record<string, unknown>;
  const baseTooltip = isRecord(record.tooltip) ? record.tooltip : {};
  const baseLegend = isRecord(record.legend) ? record.legend : {};
  return {
    ...option,
    backgroundColor: "transparent",
    color: (record.color as string[] | undefined) ?? [
      palette.series,
      palette.series2,
      palette.warning,
    ],
    textStyle: {
      color: palette.text,
      fontFamily:
        'ui-sans-serif, -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif',
      ...(isRecord(record.textStyle) ? record.textStyle : {}),
    },
    tooltip: {
      confine: true,
      backgroundColor: palette.card,
      borderColor: palette.border,
      textStyle: { color: palette.text, fontSize: 12 },
      ...baseTooltip,
    },
    legend: {
      textStyle: { color: palette.text },
      ...baseLegend,
    },
    ...(record.xAxis !== undefined ? { xAxis: themeAxis(record.xAxis, palette) } : {}),
    ...(record.yAxis !== undefined ? { yAxis: themeAxis(record.yAxis, palette) } : {}),
  } as EChartsOption;
}

export function EChartsChart({
  option,
  table,
  height = 300,
  ariaLabel,
  className,
}: {
  option: EChartsOption;
  table: ChartTable;
  height?: number;
  ariaLabel: string;
  className?: string;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const { resolvedTheme } = useTheme();
  const [mounted, setMounted] = useState(false);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  const [motionVersion, setMotionVersion] = useState(0);

  useEffect(() => setMounted(true), []);

  useEffect(() => {
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = () => setMotionVersion((value) => value + 1);
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, []);

  const palette = useMemo(
    () => {
      void resolvedTheme;
      void mounted;
      return readPalette();
    },
    [resolvedTheme, mounted],
  );

  const themedOption = useMemo(() => applyTheme(option, palette), [option, palette]);

  useEffect(() => {
    if (!mounted || !containerRef.current) return;
    let disposed = false;
    let chart: { setOption: (o: EChartsOption, notMerge?: boolean) => void; resize: () => void; dispose: () => void } | null = null;
    let observer: ResizeObserver | null = null;
    const element = containerRef.current;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    setReady(false);
    setFailed(false);

    void import("echarts")
      .then((echarts) => {
        if (disposed) return;
        chart = echarts.init(element, undefined, { renderer: "canvas" });
        chart.setOption({ ...themedOption, animation: !reduce }, true);
        observer = new ResizeObserver(() => chart?.resize());
        observer.observe(element);
        setReady(true);
      })
      .catch(() => {
        if (!disposed) setFailed(true);
      });

    const onWindowResize = () => chart?.resize();
    window.addEventListener("resize", onWindowResize);

    return () => {
      disposed = true;
      window.removeEventListener("resize", onWindowResize);
      observer?.disconnect();
      chart?.dispose();
      chart = null;
    };
  }, [mounted, themedOption, resolvedTheme, motionVersion]);

  return (
    <div className={cn("min-w-0 space-y-3", className)}>
      <figure className="min-w-0">
        <div className="relative w-full overflow-hidden" style={{ height }}>
          <div
            ref={containerRef}
            className="size-full"
            role="img"
            aria-label={ariaLabel}
          />
          {!ready && !failed ? (
            <div className="pointer-events-none absolute inset-0 grid place-items-center text-xs text-muted-foreground">
              <span className="inline-flex items-center gap-2">
                <LoaderCircle className="size-4 animate-spin" aria-hidden="true" />
                正在绘制图表…
              </span>
            </div>
          ) : null}
          {failed ? (
            <div className="absolute inset-0 grid place-items-center px-4 text-center text-xs leading-5 text-muted-foreground">
              <span className="inline-flex items-center gap-2">
                <AlertTriangle className="size-4 text-warning" aria-hidden="true" />
                图表暂时无法显示，请使用下方数据表。
              </span>
            </div>
          ) : null}
        </div>
      </figure>

      <details className="group rounded-xl border border-border bg-background/60 px-3 py-2 text-sm">
        <summary className="cursor-pointer list-none text-xs font-medium text-muted-foreground transition-colors hover:text-foreground">
          查看数据表
        </summary>
        <div className="table-wrap mt-2.5 max-h-72 overflow-auto">
          <table className="data-table">
            {table.caption ? <caption className="px-3 py-2 text-left text-xs text-muted-foreground">{table.caption}</caption> : null}
            <thead>
              <tr>
                {table.columns.map((column) => (
                  <th key={column.key} style={{ textAlign: column.align ?? "left" }}>
                    {column.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {table.rows.length ? (
                table.rows.map((row, rowIndex) => (
                  <tr key={rowIndex}>
                    {table.columns.map((column) => (
                      <td key={column.key} style={{ textAlign: column.align ?? "left" }}>
                        {row[column.key] ?? "—"}
                      </td>
                    ))}
                  </tr>
                ))
              ) : (
                <tr>
                  <td colSpan={table.columns.length} className="text-center text-muted-foreground">
                    暂无数据
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}
