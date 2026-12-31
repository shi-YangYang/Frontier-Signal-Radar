import type { AnyRecord } from "@/lib/normalize";

export type ReportSectionDraft = { key: string; title: string; body: string };
export type ReportTemplateSection = { key: string; title: string };
export type ReportExportFormat = "markdown" | "csv" | "html" | "pdf";

export const REPORT_KIND_OPTIONS = [
  { value: "weekly", label: "周报" },
  { value: "daily", label: "日报" },
  { value: "monthly", label: "月报" },
  { value: "topic", label: "专题报告" },
];

export const REPORT_CADENCE_OPTIONS = [
  { value: "daily", label: "每日" },
  { value: "weekly", label: "每周" },
  { value: "monthly", label: "每月" },
];

export const REPORT_TIMEZONE_OPTIONS = [
  "Asia/Shanghai",
  "UTC",
  "Asia/Tokyo",
  "Europe/London",
  "America/New_York",
].map((value) => ({ value, label: value }));

export const REPORT_EXPORT_FORMAT_LABELS: Record<ReportExportFormat, string> = {
  markdown: "Markdown",
  csv: "CSV",
  html: "HTML",
  pdf: "PDF",
};

export const REPORT_EXPORT_EXTENSIONS: Record<ReportExportFormat, string> = {
  markdown: "md",
  csv: "csv",
  html: "html",
  pdf: "pdf",
};

export const DEFAULT_REPORT_SECTIONS: ReportSectionDraft[] = [
  { key: "summary", title: "摘要", body: "" },
  { key: "changes", title: "关键变化", body: "" },
  { key: "impacts", title: "影响与假设", body: "" },
  { key: "actions", title: "待办", body: "" },
  { key: "sources", title: "来源与缺口", body: "" },
];

export function reportKindLabel(value: unknown): string {
  const key = typeof value === "string" ? value : "";
  return REPORT_KIND_OPTIONS.find((item) => item.value === key)?.label ?? (key || "报告");
}

export function reportCadenceLabel(value: unknown): string {
  const key = typeof value === "string" ? value : "";
  return REPORT_CADENCE_OPTIONS.find((item) => item.value === key)?.label ?? (key || "计划");
}

export function reportTimezonesWith(current: string): { value: string; label: string }[] {
  if (!current || REPORT_TIMEZONE_OPTIONS.some((item) => item.value === current)) {
    return REPORT_TIMEZONE_OPTIONS;
  }
  return [{ value: current, label: current }, ...REPORT_TIMEZONE_OPTIONS];
}

export function templateSectionsOf(template: unknown): ReportTemplateSection[] {
  const record = (template && typeof template === "object" ? template : {}) as AnyRecord;
  const raw = Array.isArray(record.sections) ? record.sections : [];
  const sections: ReportTemplateSection[] = [];
  raw.forEach((entry, index) => {
    if (typeof entry === "string") {
      const title = entry.trim();
      if (title) sections.push({ key: `section-${index + 1}`, title });
      return;
    }
    if (!entry || typeof entry !== "object") return;
    const item = entry as AnyRecord;
    const key = typeof item.key === "string" && item.key.trim() ? item.key.trim() : `section-${index + 1}`;
    const title =
      typeof item.title === "string" && item.title.trim()
        ? item.title.trim()
        : typeof item.name === "string" && item.name.trim()
          ? item.name.trim()
          : `章节 ${index + 1}`;
    sections.push({ key, title });
  });
  return sections;
}

/**
 * Apply template structure while keeping bodies of matching draft sections.
 * Non-empty custom sections not covered by the template are kept after it.
 */
export function applyTemplateSections(
  current: ReportSectionDraft[],
  template: unknown,
): ReportSectionDraft[] {
  const incoming = templateSectionsOf(template);
  if (incoming.length === 0) return current;
  const pool = current.map((section) => ({ ...section }));
  const applied: ReportSectionDraft[] = incoming.map((templateSection) => {
    let matchIndex = pool.findIndex((section) => section.key === templateSection.key);
    if (matchIndex < 0) {
      matchIndex = pool.findIndex((section) => section.title.trim() === templateSection.title.trim());
    }
    if (matchIndex >= 0) {
      const [matched] = pool.splice(matchIndex, 1);
      return { ...templateSection, body: matched.body };
    }
    return { ...templateSection, body: "" };
  });

  const usedKeys = new Set(applied.map((section) => section.key));
  let counter = applied.length + 1;
  const extras: ReportSectionDraft[] = [];
  for (const section of pool) {
    if (!section.body.trim() && !section.title.trim()) continue;
    let key = section.key;
    while (usedKeys.has(key)) key = `section-${counter++}`;
    usedKeys.add(key);
    extras.push({ ...section, key });
  }
  return [...applied, ...extras];
}
