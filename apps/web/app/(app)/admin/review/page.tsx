"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Check, RefreshCw, ShieldCheck, X } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, CardHeader, CardTitle, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect, FormField, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack } from "@/components/ui/page";
import { ApiError, post, toApiError, withQuery } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { listOf, optionalText, toRecord, toText, type AnyRecord } from "@/lib/normalize";
import { cn } from "@/lib/ui";

const KIND_OPTIONS = [
  { value: "all", label: "全部类型" },
  { value: "correction", label: "纠错" },
  { value: "retraction", label: "撤回" },
  { value: "merge", label: "合并" },
  { value: "split", label: "拆分" },
  { value: "profile", label: "画像" },
  { value: "report", label: "报告" },
  { value: "other", label: "其他" },
];
const STATUS_OPTIONS = [
  { value: "pending", label: "待处理" },
  { value: "all", label: "全部状态" },
  { value: "approved", label: "已通过" },
  { value: "rejected", label: "已退回" },
];
const KIND_LABELS: Record<string, string> = Object.fromEntries(KIND_OPTIONS.filter((item) => item.value !== "all").map((item) => [item.value, item.label]));

function pretty(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string") return value;
  try { return JSON.stringify(value, null, 2); } catch { return String(value); }
}

function sideLinks(review: AnyRecord): { label: string; href: string }[] {
  const links: { label: string; href: string }[] = [];
  const add = (id: unknown, label: string, prefix: string) => {
    const text = optionalText(id);
    if (text) links.push({ label, href: `${prefix}/${encodeURIComponent(text)}` });
  };
  const before = toRecord(review.before);
  const after = toRecord(review.after);
  add(after.sourceEventId ?? before.sourceEventId ?? review.sourceRev, "查看变更前事件", "/events");
  add(after.targetEventId ?? before.targetEventId ?? review.targetRev, "查看变更后事件", "/events");
  add(after.eventId ?? before.eventId ?? review.eventId, "查看关联事件", "/events");
  return links;
}

export default function AdminReviewPage() {
  const { scopeId, refresh: refreshSession } = useSession();
  const [kind, setKind] = useState("all");
  const [status, setStatus] = useState("pending");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [decisionError, setDecisionError] = useState<ApiError | null>(null);

  const listQuery = useApi<unknown>(
    withQuery("/reviews", { kind: kind === "all" ? undefined : kind, status: status === "all" ? undefined : status, scopeId: scopeId || undefined, limit: 100 }),
  );
  const reviews = useMemo(() => listOf(listQuery.data), [listQuery.data]);
  const detailQuery = useApi<unknown>(selectedId ? `/reviews/${encodeURIComponent(selectedId)}` : null);
  const selected = useMemo(() => {
    if (detailQuery.data) return toRecord(detailQuery.data);
    return reviews.find((item) => toText(item.id) === selectedId) ?? null;
  }, [detailQuery.data, reviews, selectedId]);

  useEffect(() => {
    if (selectedId && reviews.some((item) => toText(item.id) === selectedId)) return;
    setSelectedId(reviews.length ? toText(reviews[0].id) : null);
  }, [reviews, selectedId]);

  useEffect(() => {
    setReason("");
    setDecisionError(null);
  }, [selectedId]);

  const refreshAll = async () => {
    listQuery.refresh();
    if (selectedId) detailQuery.refresh();
    await refreshSession();
  };

  const decide = async (decision: "approved" | "rejected") => {
    if (!selectedId || busy) return;
    setDecisionError(null);
    if (decision === "rejected" && !reason.trim()) {
      setDecisionError(new ApiError("退回审核时必须填写理由", { status: 422, fieldErrors: { reason: ["退回审核时必须填写理由"] } }));
      return;
    }
    setBusy(true);
    try {
      await post(`/reviews/${encodeURIComponent(selectedId)}/decision`, { decision, ...(reason.trim() ? { reason: reason.trim() } : {}) });
      toast.success(decision === "approved" ? "审核已通过" : "审核已退回");
      setReason("");
      await refreshAll();
    } catch (err) {
      setDecisionError(toApiError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <PageStack>
      <PageHeader
        eyebrow="管理端"
        title="内容治理"
        description="对照证据与差异处理待审纠错、合并、画像与报告审批。裁决会记录操作者、理由与前后快照。"
        actions={<Button variant="secondary" size="sm" className="h-9" onClick={() => void refreshAll()} disabled={listQuery.loading}><RefreshCw className="size-3.5" aria-hidden="true" />刷新</Button>}
      />

      <div className="flex flex-wrap items-center gap-2 rounded-2xl border border-border bg-card p-2.5">
        <div className="w-[138px]"><FieldSelect value={kind} onValueChange={setKind} options={KIND_OPTIONS} ariaLabel="审核类型" className="[&_button]:h-8 [&_button]:rounded-full [&_button]:px-3 [&_button]:text-xs" /></div>
        <div className="w-[128px]"><FieldSelect value={status} onValueChange={setStatus} options={STATUS_OPTIONS} ariaLabel="审核状态" className="[&_button]:h-8 [&_button]:rounded-full [&_button]:px-3 [&_button]:text-xs" /></div>
        <span className="num ml-auto text-xs text-muted-foreground">{reviews.length} 项待审 / 已审</span>
      </div>

      {listQuery.loading && !listQuery.data ? <LoadingState label="正在读取待审队列…" rows={4} /> : listQuery.error && !listQuery.data ? <ErrorState error={listQuery.error} onRetry={listQuery.refresh} /> : reviews.length === 0 ? (
        <EmptyState
          icon={ShieldCheck}
          title={status === "pending" ? "当前没有待审事项" : "当前筛选没有审核记录"}
          description={
            status === "pending"
              ? "新的纠错、合并、画像或报告审批会出现在这里。"
              : "可以切换类型或状态查看其他审核记录。"
          }
          action={
            status !== "pending" ? (
              <Button variant="secondary" size="sm" onClick={() => { setKind("all"); setStatus("all"); }}>
                清除筛选
              </Button>
            ) : undefined
          }
        />
      ) : (
        <div className="grid gap-5 lg:grid-cols-[minmax(280px,340px)_minmax(0,1fr)]">
          <section aria-label="审核列表" className="space-y-2">
            {reviews.map((review, index) => {
              const id = toText(review.id, `review-${index}`);
              const active = id === selectedId;
              return (
                <button key={id} type="button" onClick={() => setSelectedId(id)} aria-pressed={active} className={cn("w-full rounded-2xl border px-4 py-3 text-left transition-colors", active ? "border-[color-mix(in_oklab,var(--primary)_50%,var(--border))] bg-primary/5" : "border-border bg-card hover:border-border-strong")}>
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="chip">{KIND_LABELS[toText(review.kind)] ?? toText(review.kind, "审核")}</span>
                    <StatusBadge kind="review" value={review.status} />
                  </div>
                  <p className="mt-1.5 line-clamp-2 text-sm font-semibold leading-6 text-foreground">{toText(review.title, toText(review.reason, "未命名审核"))}</p>
                  <p className="mt-1 text-xs text-muted-foreground">{fmtDateTime(review.createdAt ?? review.created_at)} · 范围 {toText(review.scopeId ?? review.scope_id, "—")}</p>
                </button>
              );
            })}
          </section>

          <section className="min-w-0" aria-label="审核详情">
            {detailQuery.loading && !selected ? <LoadingState label="正在读取审核详情…" rows={4} /> : detailQuery.error && !selected ? <ErrorState error={detailQuery.error} onRetry={() => selectedId && detailQuery.refresh()} /> : selected ? (
              <div className="page-stack">
                <Card size="compact" className="gap-3">
                  <CardHeader className="px-4 sm:px-5">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div><div className="flex flex-wrap items-center gap-1.5"><span className="chip">{KIND_LABELS[toText(selected.kind)] ?? toText(selected.kind, "审核")}</span><StatusBadge kind="review" value={selected.status} /></div><CardTitle as="h2" className="mt-2 text-[17px] font-semibold">{toText(selected.title, "审核事项")}</CardTitle></div>
                    </div>
                  </CardHeader>
                  <CardContent className="space-y-3 px-4 sm:px-5">
                    <dl className="grid gap-2 text-sm sm:grid-cols-2">
                      <div><dt className="text-xs text-muted-foreground">范围 / 密级</dt><dd className="mt-0.5 text-foreground">{toText(selected.scopeId ?? selected.scope_id, "—")} / {toText(selected.classification, "—")}</dd></div>
                      <div><dt className="text-xs text-muted-foreground">提交人 / 时间</dt><dd className="mt-0.5 text-foreground">{toText(selected.createdBy ?? selected.created_by, "—")} · {fmtDateTime(selected.createdAt ?? selected.created_at)}</dd></div>
                      <div className="sm:col-span-2"><dt className="text-xs text-muted-foreground">提交理由</dt><dd className="mt-0.5 whitespace-pre-wrap text-foreground/85">{toText(selected.reason, "未填写理由")}</dd></div>
                      <div className="sm:col-span-2"><dt className="text-xs text-muted-foreground">影响范围</dt><dd className="mt-0.5 text-foreground/85">{optionalText(selected.impactSummary ?? selected.impact_summary) ?? (selected.affectedCount ?? selected.affected_count ? `影响 ${toText(selected.affectedCount ?? selected.affected_count)} 个对象` : "提交信息未提供额外影响范围；通过后将按审核类型应用到目标对象。")}</dd></div>
                    </dl>
                    <div className="flex flex-wrap gap-3 text-xs">
                      {sideLinks(selected).map((link) => <Link key={link.href} href={link.href} className="link">{link.label}</Link>)}
                    </div>
                    {optionalText(selected.decisionReason ?? selected.decision_reason) ? <InlineAlert variant="neutral" title="已记录裁决说明">{toText(selected.decisionReason ?? selected.decision_reason)}</InlineAlert> : null}
                  </CardContent>
                </Card>

                <div className="grid gap-3 md:grid-cols-2">
                  <Card size="compact" className="min-w-0 gap-2">
                    <CardHeader className="px-4"><CardTitle as="h3" className="text-sm font-semibold">变更前（before）</CardTitle></CardHeader>
                    <CardContent className="px-4"><pre className="max-h-[380px] overflow-auto rounded-xl border border-border bg-background/60 p-3 font-mono text-xs leading-5 whitespace-pre-wrap break-words text-foreground/85">{pretty(selected.before)}</pre></CardContent>
                  </Card>
                  <Card size="compact" className="min-w-0 gap-2">
                    <CardHeader className="px-4"><CardTitle as="h3" className="text-sm font-semibold">变更后（after）</CardTitle></CardHeader>
                    <CardContent className="px-4"><pre className="max-h-[380px] overflow-auto rounded-xl border border-border bg-background/60 p-3 font-mono text-xs leading-5 whitespace-pre-wrap break-words text-foreground/85">{pretty(selected.after)}</pre></CardContent>
                  </Card>
                </div>

                <Card size="compact" className="gap-3">
                  <CardHeader className="px-4 sm:px-5"><CardTitle as="h2" className="text-base font-semibold">裁决</CardTitle><p className="text-xs leading-5 text-muted-foreground">通过或退回都会记录理由；退回必填理由。提交人不能裁决自己创建的审核。</p></CardHeader>
                  <CardContent className="space-y-3 px-4 sm:px-5">
                    {decisionError ? <InlineAlert variant="danger" title={decisionError.status === 403 ? "当前账号无权裁决" : decisionError.status === 409 ? "该审核已处理" : "裁决未完成"}>{decisionError.status === 403 ? decisionError.message || "需要同范围审核权限，且不能裁决自己创建的审核。" : decisionError.message || "请检查理由后重试。"}</InlineAlert> : null}
                    {toText(selected.status) === "pending" ? (
                      <>
                        <FormField label="裁决理由" htmlFor="review-reason" hint="退回时必填；通过时可选填。"><Textarea id="review-reason" rows={3} value={reason} onChange={(event) => setReason(event.target.value)} placeholder="说明通过依据或退回需要补充的内容" disabled={busy} /></FormField>
                        <div className="flex flex-wrap justify-end gap-2">
                          <Button variant="secondary" size="sm" onClick={() => void decide("rejected")} disabled={busy}><X className="size-3.5" aria-hidden="true" />退回</Button>
                          <Button size="sm" onClick={() => void decide("approved")} disabled={busy}><Check className="size-3.5" aria-hidden="true" />通过</Button>
                        </div>
                      </>
                    ) : <p className="text-sm text-muted-foreground">该事项已处理（当前状态：{toText(selected.status)}），不能重复裁决。</p>}
                  </CardContent>
                </Card>
              </div>
            ) : <p className="rounded-2xl border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">从左侧选择一项审核查看证据与差异。</p>}
          </section>
        </div>
      )}
    </PageStack>
  );
}
