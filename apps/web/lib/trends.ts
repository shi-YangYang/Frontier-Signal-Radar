import { optionalNumber, optionalText, toBool, toRecord, toText, type AnyRecord } from "@/lib/normalize";

/** Extracts trend rows from the various accepted API envelopes. */
export function trendRows(payload: unknown): AnyRecord[] {
  const root = toRecord(payload);
  const candidates: unknown[] = [
    root.result,
    root.topics,
    root.items,
    root.themes,
    root.trends,
    root.rows,
    root.snapshots,
  ];
  for (const candidate of candidates) {
    if (Array.isArray(candidate)) return candidate.map(toRecord);
    if (candidate && typeof candidate === "object") {
      const nested = toRecord(candidate);
      for (const key of ["items", "themes", "trends", "rows", "result", "topics"]) {
        if (Array.isArray(nested[key])) return (nested[key] as unknown[]).map(toRecord);
      }
    }
  }
  return [];
}

export function trendId(row: AnyRecord, index = 0): string {
  return optionalText(row.id ?? row.themeId ?? row.theme_id ?? row.topicId ?? row.topic_id) ?? `trend-${index}`;
}

export function trendName(row: AnyRecord): string {
  return (
    optionalText(row.name ?? row.theme ?? row.themeName ?? row.theme_name ?? row.topic ?? row.title ?? row.label) ??
    "未命名主题"
  );
}

export function trendCurrent(row: AnyRecord): number | null {
  return optionalNumber(
    row.current ?? row.currentCount ?? row.current_count ?? row.count ?? row.events ?? row.value,
  );
}

export function trendPrevious(row: AnyRecord): number | null {
  return optionalNumber(
    row.previous ?? row.previousCount ?? row.previous_count ?? row.prev ?? row.prevCount ?? row.previousValue,
  );
}

export function trendGrowth(row: AnyRecord): number | null {
  const change = toRecord(row.change);
  const value = optionalNumber(
    row.growth ??
      row.growthRate ??
      row.growth_rate ??
      row.changeRate ??
      row.change_rate ??
      row.delta ??
      row.rate ??
      change.value ??
      change.rate,
  );
  if (value === null) return null;
  return Math.abs(value) > 5 ? value / 100 : value;
}

export function trendCoverage(row: AnyRecord): number | null {
  const value = optionalNumber(
    row.coverage ??
      row.currentCoverage ??
      row.current_coverage ??
      row.coverageRate ??
      row.coverage_rate ??
      (typeof row.coverage === "object" ? toRecord(row.coverage).current : undefined),
  );
  if (value === null) return null;
  return value > 1 ? value / 100 : value;
}

export function trendPreviousCoverage(row: AnyRecord): number | null {
  const value = optionalNumber(
    row.previousCoverage ?? row.previous_coverage ?? row.prevCoverage ?? row.prev_coverage,
  );
  if (value === null) return null;
  return value > 1 ? value / 100 : value;
}

export function trendOrigins(row: AnyRecord): number | null {
  return optionalNumber(
    row.originCount ??
      row.origin_count ??
      row.independentOrigins ??
      row.independent_origins ??
      row.origins ??
      row.independentSources,
  );
}

export function trendAccelerating(row: AnyRecord): boolean {
  return toBool(row.accelerating ?? row.accelerated ?? row.isAccelerating ?? row.is_accelerating ?? row.acceleration);
}

export function trendSufficient(row: AnyRecord): boolean {
  if (row.sufficient === false || row.rankable === false || row.comparable === false) return false;
  const coverage = trendCoverage(row);
  const prevCoverage = trendPreviousCoverage(row);
  if (coverage !== null && coverage < 0.8) return false;
  if (prevCoverage !== null && prevCoverage < 0.8) return false;
  return true;
}

export function trendReason(row: AnyRecord): string {
  return toText(
    row.gapReason ??
      row.gap_reason ??
      row.note ??
      row.reason ??
      row.status ??
      row.sampleStatus,
  );
}

export type TrendStatus = "ok" | "new" | "insufficient" | "coverage_gap" | "no_change";

export function trendStatus(row: AnyRecord): TrendStatus {
  const coverage = trendCoverage(row);
  const prevCoverage = trendPreviousCoverage(row);
  if ((coverage !== null && coverage < 0.8) || (prevCoverage !== null && prevCoverage < 0.8) || !trendSufficient(row)) {
    return "coverage_gap";
  }
  const change = toRecord(row.change);
  const raw = toText(change.status ?? row.status ?? row.changeType ?? row.change_type).toLowerCase();
  const label = toText(change.label ?? row.changeLabel);
  const current = trendCurrent(row) ?? 0;
  const previous = trendPrevious(row);
  if (["new", "新增"].includes(raw) || label === "新增" || (previous !== null && previous === 0 && current > 0)) return "new";
  if (["insufficient", "insufficient_sample", "样本不足"].includes(raw) || label.includes("样本不足") || (previous !== null && previous > 0 && previous < 5)) return "insufficient";
  if (previous === 0 && current === 0) return "no_change";
  return "ok";
}

export function trendChangeText(row: AnyRecord): { text: string; tone: "up" | "down" | "flat" | "muted" } {
  const status = trendStatus(row);
  const growth = trendGrowth(row);
  const previous = trendPrevious(row);
  const current = trendCurrent(row) ?? 0;
  const change = toRecord(row.change);
  const label = toText(change.label ?? row.changeLabel).trim();
  if (status === "coverage_gap") return { text: "覆盖不足", tone: "muted" };
  if (status === "new") return { text: label || "新增", tone: "up" };
  if (status === "insufficient") return { text: label || "样本不足", tone: "muted" };
  if (status === "no_change" || (previous === 0 && current === 0)) return { text: "无变化", tone: "flat" };
  if (growth === null) return { text: "—", tone: "muted" };
  if (growth > 0) return { text: `+${(growth * 100).toFixed(0)}%`, tone: "up" };
  if (growth < 0) return { text: `${(growth * 100).toFixed(0)}%`, tone: "down" };
  return { text: "0%", tone: "flat" };
}
