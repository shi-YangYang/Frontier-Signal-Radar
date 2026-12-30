"use client";

import { useMemo, useState, type FormEvent } from "react";
import Link from "next/link";
import { CheckCircle2, Send } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent, CardHeader, CardTitle, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect, FormField, Input, Textarea } from "@/components/ui/form";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { post, toApiError, withQuery } from "@/lib/api";
import { fmtDateTime, safeExternalUrl } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { listOf, optionalText, toRecord, toText } from "@/lib/normalize";

const CHANNEL_OPTIONS = [
  { value: "manual", label: "网页提交" },
  { value: "email", label: "邮件线索" },
  { value: "social", label: "社交平台" },
  { value: "community", label: "社区 / 论坛" },
  { value: "other", label: "其他" },
];

type SubmitResult = { id?: string; status: string; duplicate: boolean; linkedEventId?: string; duplicateOf?: string; message?: string };

export default function SubmitPage() {
  const { scopeId, scopes } = useSession();
  const historyQuery = useApi<unknown>(withQuery("/submissions", { scopeId: scopeId || undefined, limit: 50 }));
  const history = useMemo(() => listOf(historyQuery.data), [historyQuery.data]);
  const [url, setUrl] = useState("");
  const [title, setTitle] = useState("");
  const [reason, setReason] = useState("");
  const [channel, setChannel] = useState("manual");
  const [targetScope, setTargetScope] = useState(scopeId || scopes[0]?.id || "none");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [result, setResult] = useState<SubmitResult | null>(null);

  const scopeOptions = scopes.length ? scopes.map((scope) => ({ value: scope.id, label: scope.name })) : [{ value: "none", label: "个人范围" }];

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setResult(null);
    const errors: Record<string, string> = {};
    const safeUrl = safeExternalUrl(url.trim());
    if (!url.trim()) errors.url = "请填写链接";
    else if (!safeUrl) errors.url = "请输入有效的 http(s) 链接";
    if (!title.trim()) errors.title = "请填写标题";
    if (!reason.trim()) errors.reason = "请说明这条线索为什么值得关注";
    setFieldErrors(errors);
    if (Object.keys(errors).length > 0) return;
    setBusy(true);
    try {
      const response = await post<unknown>("/submissions", {
        url: safeUrl,
        title: title.trim(),
        reason: reason.trim(),
        channel,
        ...(targetScope !== "none" ? { scopeId: targetScope } : {}),
      });
      const data = toRecord(response.data);
      const nested = toRecord(data.submission);
      const merged = { ...nested, ...data };
      setResult({
        id: optionalText(merged.id ?? data.submissionId ?? data.submission_id),
        status: toText(merged.status, "pending"),
        duplicate: Boolean(merged.duplicate ?? merged.isDuplicate ?? merged.duplicateOf ?? merged.duplicate_of),
        linkedEventId: optionalText(merged.linkedEventId ?? merged.linked_event_id ?? merged.eventId),
        duplicateOf: optionalText(merged.duplicateOf ?? merged.duplicate_of),
        message: optionalText(merged.message ?? merged.dedupeMessage),
      });
      toast.success("线索已提交");
      setUrl(""); setTitle(""); setReason("");
      historyQuery.refresh();
    } catch (err) {
      const apiError = toApiError(err);
      setError(apiError.message || "提交失败，请稍后重试。");
      const nextErrors: Record<string, string> = {};
      for (const key of ["url", "title", "reason", "channel", "scopeId"]) {
        const msg = apiError.fieldErrors[key]?.[0];
        if (msg) nextErrors[key] = msg;
      }
      setFieldErrors(nextErrors);
    } finally {
      setBusy(false);
    }
  };

  return (
    <PageStack>
      <PageHeader
        eyebrow="线索"
        title="提交情报"
        description="提交公开链接作为采集线索。系统会查重并进入待审队列，不会绕过来源许可或访问权限。"
      />

      <Card size="compact" className="gap-4">
        <CardHeader className="px-4 sm:px-5"><CardTitle as="h2" className="text-base font-semibold">提交公开链接</CardTitle></CardHeader>
        <CardContent className="space-y-3 px-4 sm:px-5">
          {error ? <InlineAlert variant="danger" title="提交未完成">{error}</InlineAlert> : null}
          {result ? (
            <InlineAlert variant={result.duplicate ? "warning" : "success"} title={result.duplicate ? "疑似重复线索" : result.status === "pending" ? "已进入待审核队列" : "提交成功"} action={result.linkedEventId || result.duplicateOf ? <Link href={`/events/${encodeURIComponent(result.linkedEventId ?? result.duplicateOf ?? "")}`} className="link text-sm">查看已关联事件</Link> : undefined}>
              <span className="inline-flex items-start gap-2"><CheckCircle2 className="mt-0.5 size-4 shrink-0" aria-hidden="true" /><span>提交编号：{result.id ?? "待分配"} · 状态：{result.status}{result.message ? ` · ${result.message}` : ""}{result.duplicate ? "。该链接可能对应已有事件，审核人将确认后处理。" : "。审核通过后会进入标准化与归并流程。"}</span></span>
            </InlineAlert>
          ) : null}
          <form onSubmit={submit} className="space-y-3">
            <FormField label="公开链接" htmlFor="submission-url" required error={fieldErrors.url}><Input id="submission-url" value={url} onChange={(value) => { setUrl(value); setFieldErrors((current) => ({ ...current, url: "" })); }} placeholder="https://example.com/article" disabled={busy} /></FormField>
            <FormField label="标题" htmlFor="submission-title" required error={fieldErrors.title}><Input id="submission-title" value={title} onChange={(value) => { setTitle(value); setFieldErrors((current) => ({ ...current, title: "" })); }} placeholder="这条线索的标题" disabled={busy} /></FormField>
            <FormField label="推荐理由" htmlFor="submission-reason" required error={fieldErrors.reason} hint="说明与当前范围或团队工作有什么关系，以及需要核实什么。"><Textarea id="submission-reason" rows={3} value={reason} onChange={(event) => { setReason(event.target.value); setFieldErrors((current) => ({ ...current, reason: "" })); }} placeholder="例如：官方发布新版本并调整了 API 定价，涉及我们正在跟踪的产品。" disabled={busy} /></FormField>
            <div className="grid gap-3 sm:grid-cols-2">
              <FieldSelect label="线索渠道" value={channel} onValueChange={setChannel} options={CHANNEL_OPTIONS} disabled={busy} />
              <FieldSelect label="提交到范围" value={targetScope} onValueChange={setTargetScope} options={scopeOptions} disabled={busy || scopes.length === 0} />
            </div>
            <div className="flex justify-end"><Button type="submit" size="sm" disabled={busy}><Send className="size-3.5" aria-hidden="true" />{busy ? "正在提交…" : "提交线索"}</Button></div>
          </form>
        </CardContent>
      </Card>

      <section className="space-y-3" aria-labelledby="submission-history">
        <SectionHeading id="submission-history" title="我的提交记录" meta={`${history.length} 条`} />
        {historyQuery.loading && !historyQuery.data ? <LoadingState label="正在读取提交记录…" rows={3} /> : historyQuery.error && !historyQuery.data ? <ErrorState error={historyQuery.error} onRetry={historyQuery.refresh} /> : history.length === 0 ? (
          <EmptyState title="还没有提交记录" description="提交链接后，这里会显示查重与审核状态。" />
        ) : (
          <Card size="compact" className="gap-0 py-1">
            <CardContent className="divide-y divide-border px-4 sm:px-5">
              {history.map((item, index) => {
                const id = toText(item.id, `submission-${index}`);
                const linked = optionalText(item.linkedEventId ?? item.linked_event_id ?? item.duplicateOf ?? item.duplicate_of);
                return (
                  <div key={id} className="py-3.5">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <p className="min-w-0 flex-1 text-sm font-semibold leading-6 text-foreground">{toText(item.title, "未命名线索")}</p>
                      <StatusBadge kind="submission" value={item.status} />
                    </div>
                    <p className="mt-1 break-all text-xs text-muted-foreground">{toText(item.url)}</p>
                    <p className="mt-1 text-xs text-muted-foreground">提交于 {fmtDateTime(item.createdAt ?? item.created_at)}{optionalText(item.reason) ? ` · ${toText(item.reason)}` : ""}</p>
                    {linked ? <Link href={`/events/${encodeURIComponent(linked)}`} className="link mt-1 inline-block text-xs">{item.duplicateOf || item.duplicate_of || item.duplicate ? "查看重复事件" : "查看关联事件"}</Link> : null}
                  </div>
                );
              })}
            </CardContent>
          </Card>
        )}
      </section>
    </PageStack>
  );
}
