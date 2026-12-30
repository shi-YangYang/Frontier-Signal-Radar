"use client";

import { ExternalLink, FileText, Link2, ShieldAlert, X } from "lucide-react";
import { Drawer } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { StatusBadge } from "@/components/ui/feedback";
import { fmtDateTime, safeExternalUrl } from "@/lib/format";
import { rightsLabel } from "@/lib/labels";
import { isRecord, toRecord, toText, type AnyRecord } from "@/lib/normalize";
import { buttonClass } from "@/lib/ui";

type EvidenceMeta = {
  id: string;
  title: string;
  publisher: string;
  url?: string;
  rights: string;
  quote: string;
  publishedAt: unknown;
  observedAt: unknown;
  rev?: string;
  status?: string;
  locator?: string;
  originFamily?: string;
  stance?: string;
  retrievable: boolean;
  sourceUrl?: string;
};

function normalizeEvidence(raw: AnyRecord): EvidenceMeta {
  const source = toRecord(raw.source);
  const id = toText(raw.id ?? raw.evidenceId ?? raw.evidence_id);
  const rights = toText(raw.rights ?? raw.contentLevel ?? raw.content_level ?? raw.license, "unknown");
  const url = safeExternalUrl(
    raw.url ?? raw.canonicalUrl ?? raw.canonical_url ?? source.url ?? raw.originalUrl,
  );
  const publisher = toText(
    raw.publisher ??
      raw.sourceName ??
      raw.source_name ??
      source.name ??
      raw.sourceId ??
      raw.source_id,
    "发布者未知",
  );
  const title = toText(raw.title ?? raw.postTitle ?? raw.post_title ?? raw.evidenceTitle, "来源证据");
  const revValue = raw.rev ?? raw.version ?? raw.currentRev ?? raw.current_rev;
  const stance = toText(raw.stance ?? raw.relation);
  return {
    id,
    title,
    publisher,
    url,
    rights,
    quote: toText(raw.quote ?? raw.snippet ?? raw.excerpt),
    publishedAt: raw.publishedAt ?? raw.published_at ?? raw.originalPublishedAt,
    observedAt: raw.observedAt ?? raw.observed_at ?? raw.fetchedAt ?? raw.fetched_at,
    rev: revValue !== undefined && revValue !== null && revValue !== "" ? String(revValue) : undefined,
    status: toText(raw.status) || undefined,
    locator: toText(raw.locator ?? raw.location) || undefined,
    originFamily: toText(raw.originFamily ?? raw.origin_family) || undefined,
    stance: stance || undefined,
    retrievable: raw.retrievable !== false,
    sourceUrl: safeExternalUrl(source.url),
  };
}

export function EvidenceDrawer({
  open,
  onOpenChange,
  evidence,
  selectedId,
  onSelect,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  evidence: AnyRecord[];
  selectedId: string | null;
  onSelect?: (id: string) => void;
}) {
  const selectedRaw = evidence.find((item, index) => toText(item.id ?? item.evidenceId ?? `ev-${index}`) === selectedId);
  const selected = selectedRaw ? normalizeEvidence(selectedRaw) : null;
  const linkOnly = selected?.rights === "link_only";
  const index = selected
    ? evidence.findIndex((item, i) => toText(item.id ?? item.evidenceId ?? `ev-${i}`) === selected.id)
    : -1;
  const previous = index > 0 ? evidence[index - 1] : null;
  const next = index >= 0 && index < evidence.length - 1 ? evidence[index + 1] : null;

  return (
    <Drawer
      open={open}
      onOpenChange={onOpenChange}
      side="right"
      ariaLabel="证据详情"
      labels={{ close: "关闭证据" }}
      className="w-[440px] max-w-[92vw] gap-0 p-0"
    >
      <div className="flex h-16 shrink-0 items-center justify-between gap-3 border-b border-border px-5">
        <div className="flex min-w-0 items-center gap-2">
          <span className="grid size-8 place-items-center rounded-full bg-primary/10 text-[var(--primary)]">
            <FileText className="size-4" aria-hidden="true" />
          </span>
          <div className="min-w-0">
            <p className="text-sm font-semibold text-foreground">证据详情</p>
            {evidence.length > 0 && index >= 0 ? (
              <p className="num text-[11px] text-muted-foreground">
                第 {index + 1} / {evidence.length} 条
              </p>
            ) : null}
          </div>
        </div>
        <Button variant="ghost" size="icon" aria-label="关闭证据" onClick={() => onOpenChange(false)}>
          <X className="size-4" aria-hidden="true" />
        </Button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto p-5">
        {!selected ? (
          <div className="rounded-2xl border border-dashed border-border px-4 py-8 text-center">
            <p className="text-sm font-medium text-foreground">证据不可用或无权访问</p>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">
              该证据可能已失效，或不在当前账号的可读范围内。
            </p>
          </div>
        ) : (
          <div className="space-y-5">
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="chip border-primary/25 text-[var(--primary)]">
                  {rightsLabel(selected.rights)}
                </span>
                {selected.stance === "dispute" ? (
                  <span className="chip border-[color-mix(in_oklab,var(--warning)_35%,var(--border))] text-[var(--warning)]">
                    <ShieldAlert className="size-3" aria-hidden="true" />
                    对当前事实持异议
                  </span>
                ) : selected.stance === "support" ? (
                  <span className="chip">支持</span>
                ) : null}
                {selected.status && selected.status !== "active" ? (
                  <StatusBadge
                    tone={selected.status === "retracted" ? "danger" : "warning"}
                    label={selected.status === "retracted" ? "已撤稿" : selected.status === "expired" ? "已失效" : selected.status}
                  />
                ) : null}
              </div>
              <h2 className="mt-2.5 text-[17px] font-semibold leading-6 text-foreground">
                {selected.title}
              </h2>
              <p className="mt-1 text-sm text-muted-foreground">{selected.publisher}</p>
            </div>

            <dl className="grid grid-cols-2 gap-x-4 gap-y-3 rounded-2xl border border-border bg-background/60 p-4 text-sm">
              <div>
                <dt className="text-xs text-muted-foreground">发布者</dt>
                <dd className="mt-0.5 break-words font-medium text-foreground">{selected.publisher}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">原始发布时间</dt>
                <dd className="num mt-0.5 text-foreground">{fmtDateTime(selected.publishedAt)}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">抓取时间</dt>
                <dd className="num mt-0.5 text-foreground">{fmtDateTime(selected.observedAt)}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">版本</dt>
                <dd className="num mt-0.5 text-foreground">{selected.rev ? `v${selected.rev}` : "—"}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">许可等级</dt>
                <dd className="mt-0.5 text-foreground">{rightsLabel(selected.rights)}</dd>
              </div>
              <div>
                <dt className="text-xs text-muted-foreground">来源族</dt>
                <dd className="mt-0.5 break-words text-foreground">{selected.originFamily ?? "—"}</dd>
              </div>
              {selected.locator ? (
                <div className="col-span-2">
                  <dt className="text-xs text-muted-foreground">定位</dt>
                  <dd className="mt-0.5 break-words font-mono text-xs text-foreground">{selected.locator}</dd>
                </div>
              ) : null}
              {selected.id ? (
                <div className="col-span-2">
                  <dt className="text-xs text-muted-foreground">证据编号</dt>
                  <dd className="mt-0.5 break-all font-mono text-xs text-muted-foreground">{selected.id}</dd>
                </div>
              ) : null}
            </dl>

            <div>
              <h3 className="text-sm font-semibold text-foreground">
                {linkOnly ? "原文访问" : "获准片段"}
              </h3>
              {linkOnly ? (
                <p className="mt-2 rounded-xl border border-dashed border-border bg-background/60 px-3.5 py-3 text-sm leading-6 text-muted-foreground">
                  该来源仅许可原文链接，不展示正文片段。请前往发布者页面查看完整内容。
                </p>
              ) : selected.quote ? (
                <blockquote className="quote-block mt-2 text-sm">{selected.quote}</blockquote>
              ) : (
                <p className="mt-2 text-sm leading-6 text-muted-foreground">暂无获准展示的片段。</p>
              )}
            </div>

            {!selected.retrievable ? (
              <p className="rounded-xl border border-border bg-muted/40 px-3.5 py-2.5 text-xs leading-5 text-muted-foreground">
                原文当前无法直接访问，仅保留已采集的证据记录。
              </p>
            ) : null}

            <div className="flex flex-wrap items-center gap-2">
              {selected.url ? (
                <a
                  href={selected.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className={buttonClass("primary", "sm")}
                >
                  <ExternalLink className="size-3.5" aria-hidden="true" />
                  打开原文
                </a>
              ) : (
                <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                  <Link2 className="size-3.5" aria-hidden="true" />
                  未提供原文链接
                </span>
              )}
              {selected.sourceUrl && selected.sourceUrl !== selected.url ? (
                <a
                  href={selected.sourceUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className={buttonClass("secondary", "sm")}
                >
                  访问来源主页
                </a>
              ) : null}
            </div>

            {onSelect && evidence.length > 1 ? (
              <div className="flex items-center justify-between gap-2 border-t border-border pt-4">
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!previous}
                  onClick={() => {
                    if (!previous) return;
                    const prevIndex = index - 1;
                    onSelect(toText(previous.id ?? previous.evidenceId ?? `ev-${prevIndex}`));
                  }}
                >
                  上一条
                </Button>
                <Button
                  variant="secondary"
                  size="sm"
                  disabled={!next}
                  onClick={() => {
                    if (!next) return;
                    const nextIndex = index + 1;
                    onSelect(toText(next.id ?? next.evidenceId ?? `ev-${nextIndex}`));
                  }}
                >
                  下一条
                </Button>
              </div>
            ) : null}
          </div>
        )}
      </div>
    </Drawer>
  );
}

export function evidenceIdOf(raw: AnyRecord, index = 0): string {
  return toText(raw.id ?? raw.evidenceId ?? raw.evidence_id, `ev-${index}`);
}

export function isRecordEvidence(raw: unknown): raw is AnyRecord {
  return isRecord(raw);
}
