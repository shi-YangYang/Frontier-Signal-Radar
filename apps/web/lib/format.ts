export type DateInput = unknown;

export function toDate(value: DateInput): Date | null {
  if (value === null || value === undefined || value === "") return null;
  let date: Date;
  if (value instanceof Date) date = value;
  else if (typeof value === "number") date = new Date(value < 1e11 ? value * 1000 : value);
  else if (typeof value === "string" && /^\d+$/.test(value)) {
    const n = Number(value);
    date = new Date(n < 1e11 ? n * 1000 : n);
  } else if (typeof value === "string") date = new Date(value);
  else return null;
  return Number.isNaN(date.getTime()) ? null : date;
}

const DATE_TIME = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const DATE_TIME_FULL = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const DATE_ONLY = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

const DATE_LONG = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "long",
  day: "numeric",
  weekday: "long",
});

export function fmtDateTime(value: DateInput, fallback = "—"): string {
  const date = toDate(value);
  if (!date) return fallback;
  const now = new Date();
  const sameYear = date.getFullYear() === now.getFullYear();
  return (sameYear ? DATE_TIME : DATE_TIME_FULL).format(date).replace(/\//g, "-");
}

export function fmtDateTimeWithSeconds(value: DateInput, fallback = "—"): string {
  const date = toDate(value);
  if (!date) return fallback;
  return `${DATE_TIME_FULL.format(date).replace(/\//g, "-")}:${String(date.getSeconds()).padStart(2, "0")}`;
}

export function fmtDate(value: DateInput, fallback = "—"): string {
  const date = toDate(value);
  if (!date) return fallback;
  return DATE_ONLY.format(date).replace(/\//g, "-");
}

export function fmtDateLong(value: DateInput): string {
  const date = toDate(value) ?? new Date();
  return DATE_LONG.format(date);
}

export function fmtRelative(value: DateInput, fallback = "—"): string {
  const date = toDate(value);
  if (!date) return fallback;
  const diffMs = date.getTime() - Date.now();
  const absSeconds = Math.abs(diffMs) / 1000;
  if (absSeconds < 45) return Math.abs(diffMs) < 15000 ? "刚刚" : "不到 1 分钟前";
  const formatter = new Intl.RelativeTimeFormat("zh-CN", { numeric: "auto" });
  if (absSeconds < 3600) return formatter.format(Math.round(diffMs / 60000), "minute");
  if (absSeconds < 86400) return formatter.format(Math.round(diffMs / 3600000), "hour");
  if (absSeconds < 86400 * 7) return formatter.format(Math.round(diffMs / 86400000), "day");
  return fmtDateTime(date);
}

export function localTimeZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Shanghai";
  } catch {
    return "Asia/Shanghai";
  }
}

export function fmtNumber(value: unknown, fallback = "—"): string {
  if (value === null || value === undefined || value === "") return fallback;
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return fallback;
  return new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 }).format(num);
}

export function fmtScore(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return "—";
  return new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 1 }).format(num);
}

/** Formats a 0..1 ratio as a percentage; returns fallback when missing. */
export function fmtRatio(value: unknown, digits = 0, fallback = "—"): string {
  if (value === null || value === undefined || value === "") return fallback;
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return fallback;
  return `${(num * 100).toFixed(digits)}%`;
}

/** Formats an already-percentage value (e.g. API returns 50 for 50%). */
export function fmtPercentValue(value: unknown, digits = 1, fallback = "—"): string {
  if (value === null || value === undefined || value === "") return fallback;
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return fallback;
  return `${num.toFixed(digits)}%`;
}

export function fmtSignedRatio(value: unknown, digits = 0, fallback = "—"): string {
  if (value === null || value === undefined || value === "") return fallback;
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return fallback;
  const sign = num > 0 ? "+" : "";
  return `${sign}${(num * 100).toFixed(digits)}%`;
}

export function fmtBytes(value: unknown, fallback = "—"): string {
  if (value === null || value === undefined || value === "") return fallback;
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return fallback;
  if (num < 1024) return `${num} B`;
  if (num < 1024 ** 2) return `${(num / 1024).toFixed(1)} KB`;
  if (num < 1024 ** 3) return `${(num / 1024 ** 2).toFixed(1)} MB`;
  return `${(num / 1024 ** 3).toFixed(1)} GB`;
}

export function fmtDuration(seconds: unknown, fallback = "—"): string {
  if (seconds === null || seconds === undefined || seconds === "") return fallback;
  const num = typeof seconds === "number" ? seconds : Number(seconds);
  if (!Number.isFinite(num)) return fallback;
  if (num < 60) return `${Math.round(num)} 秒`;
  if (num < 3600) return `${Math.round(num / 60)} 分钟`;
  return `${(num / 3600).toFixed(1)} 小时`;
}

export function initials(name: string | null | undefined): string {
  const trimmed = (name ?? "").trim();
  if (!trimmed) return "访";
  if (/[\u4e00-\u9fff]/.test(trimmed)) return trimmed.slice(-2);
  const parts = trimmed.split(/[\s._@-]+/).filter(Boolean);
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return `${parts[0][0] ?? ""}${parts[1][0] ?? ""}`.toUpperCase();
}

export function truncate(text: string, max = 120): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

export function rangeDays(days: number): { after: string; before: string } {
  const before = new Date();
  const after = new Date(before.getTime() - days * 86400000);
  return { after: after.toISOString(), before: before.toISOString() };
}

export function dateInputToIso(value: string): string | undefined {
  if (!value) return undefined;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? undefined : date.toISOString();
}

export function safeExternalUrl(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined;
  const trimmed = value.trim();
  if (!trimmed) return undefined;
  try {
    const url = new URL(trimmed);
    return url.protocol === "http:" || url.protocol === "https:" ? url.toString() : undefined;
  } catch {
    return undefined;
  }
}
