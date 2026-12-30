"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { Bell, CheckCheck, RefreshCw } from "lucide-react";
import { Card, CardContent, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect } from "@/components/ui/form";
import { PageHeader, PageStack, Toolbar } from "@/components/ui/page";
import { Switch } from "@/components/ui/beui";
import { post, toApiError, withQuery } from "@/lib/api";
import { fmtDateTime, fmtRelative } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { INBOX_KIND_LABELS, inboxKindLabel } from "@/lib/labels";
import { listOf, optionalNumber, optionalText, toRecord, toText, type AnyRecord } from "@/lib/normalize";
import { cn } from "@/lib/ui";

const KIND_OPTIONS = [
  { value: "all", label: "全部类型" },
  ...Object.entries(INBOX_KIND_LABELS).map(([value, label]) => ({ value, label })),
];

function reasonTextOf(item: AnyRecord): string | null {
  const reason = item.reason;
  if (typeof reason === "string" && reason.trim()) return reason;
  const record = toRecord(reason);
  for (const key of ["message", "reason", "text", "detail", "explanation"]) {
    const value = optionalText(record[key]);
    if (value) return value;
  }
  for (const key of ["delayedReason", "delayReason", "deliveryError", "lastError", "error", "note"]) {
    const value = optionalText(item[key] ?? record[key]);
    if (value) return value;
  }
  return null;
}

export default function InboxPage() {
  const [kind, setKind] = useState("all");
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [marking, setMarking] = useState(false);
  const query = useApi<unknown>(
    withQuery("/inbox", {
      kind: kind === "all" ? undefined : kind,
      unread: unreadOnly ? "true" : undefined,
      limit: 50,
    }),
  );
  const items = useMemo(() => listOf(query.data), [query.data]);
  const unreadCount = useMemo(() => {
    const root = toRecord(query.data);
    return optionalNumber(root.unreadCount ?? root.unread_count) ?? items.filter((item) => !item.readAt && !item.read_at).length;
  }, [query.data, items]);
  const unreadIds = items.filter((item) => !item.readAt && !item.read_at).map((item) => toText(item.id)).filter(Boolean);

  const markRead = async () => {
    if (unreadIds.length === 0 || marking) return;
    setMarking(true);
    setActionError(null);
    const snapshotIds = unreadIds.slice();
    try {
      await post("/inbox/read", { ids: snapshotIds });
      toast.success(`已将 ${snapshotIds.length} 条通知标为已读`);
      query.refresh();
      window.dispatchEvent(new Event("fsr:inbox-changed"));
    } catch (err) {
      setActionError(toApiError(err).message || "标记已读失败，请稍后重试。");
    } finally {
      setMarking(false);
    }
  };

  return (
    <PageStack>
      <PageHeader
        eyebrow="通知"
        title="通知中心"
        description="重要更新、待办、提及与投递异常集中在这里。已读操作只作用于当前列表快照，新到通知保持未读。"
        meta={
          <>
            <span className="num">{items.length} 条当前列表</span>
            <span className="num">{unreadCount} 条未读</span>
          </>
        }
        actions={
          <Button size="sm" className="h-9" onClick={() => void markRead()} disabled={marking || unreadIds.length === 0}>
            <CheckCheck className="size-3.5" aria-hidden="true" />
            {marking ? "正在标记…" : unreadIds.length > 0 ? `已读当前 ${unreadIds.length} 条` : "全部已读"}
          </Button>
        }
      />

      <Toolbar>
        <div className="w-[160px]">
          <FieldSelect
            value={kind}
            onValueChange={(value) => { setKind(value); setActionError(null); }}
            options={KIND_OPTIONS}
            ariaLabel="通知类型"
            className="[&_button]:h-8 [&_button]:rounded-full [&_button]:px-3 [&_button]:text-xs"
          />
        </div>
        <Switch checked={unreadOnly} onCheckedChange={(value) => { setUnreadOnly(value); setActionError(null); }} label="只看未读" />
        <Button variant="ghost" size="sm" className="ml-auto" onClick={() => query.refresh()} disabled={query.loading}>
          <RefreshCw className={cn("size-3.5", query.loading && "animate-spin")} aria-hidden="true" />
          刷新
        </Button>
      </Toolbar>

      {actionError ? <InlineAlert variant="danger" title="操作未完成">{actionError}</InlineAlert> : null}

      {query.loading && !query.data ? <LoadingState label="正在读取通知…" rows={4} /> : query.error && !query.data ? (
        <ErrorState error={query.error} title="通知暂时无法加载" onRetry={query.refresh} />
      ) : items.length === 0 ? (
        <EmptyState
          icon={Bell}
          title={unreadOnly || kind !== "all" ? "当前条件没有通知" : "暂时没有通知"}
          description={unreadOnly || kind !== "all" ? "切换类型或关闭「只看未读」查看全部通知。" : "重要更新、待办与投递异常会出现在这里。"}
          action={unreadOnly || kind !== "all" ? <Button variant="secondary" size="sm" onClick={() => { setKind("all"); setUnreadOnly(false); }}>清除筛选</Button> : undefined}
        />
      ) : (
        <div className="space-y-2.5">
          {items.map((item, index) => {
            const id = toText(item.id, `inbox-${index}`);
            const unread = !item.readAt && !item.read_at;
            const itemKind = toText(item.kind, "update");
            const eventId = optionalText(item.eventId ?? item.event_id);
            const taskId = optionalText(item.taskId ?? item.task_id);
            const reason = reasonTextOf(item);
            const href = itemKind === "todo" && taskId ? `/tasks?focus=${encodeURIComponent(taskId)}` : eventId ? `/events/${encodeURIComponent(eventId)}` : taskId ? `/tasks?focus=${encodeURIComponent(taskId)}` : null;
            const created = item.createdAt ?? item.created_at;
            const isError = itemKind === "delivery_error";
            return (
              <Card key={id} size="compact" className={cn("gap-2.5 py-3.5", unread && "border-[color-mix(in_oklab,var(--primary)_38%,var(--border))]")}>
                <CardContent className="px-4">
                  <div className="flex flex-wrap items-center gap-2">
                    {unread ? <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-[var(--primary)]"><span className="size-1.5 rounded-full bg-[var(--primary)]" aria-hidden="true" />未读</span> : <span className="text-[11px] text-muted-foreground">已读</span>}
                    <StatusBadge tone={isError ? "warning" : itemKind === "todo" ? "info" : itemKind === "mention" ? "info" : "neutral"} label={inboxKindLabel(itemKind)} showIcon={false} />
                    <span className="ml-auto flex items-center gap-2 text-xs text-muted-foreground">
                      <time title={fmtDateTime(created)}>{fmtRelative(created)}</time>
                      <span>{fmtDateTime(created)}</span>
                    </span>
                  </div>
                  <div className="mt-1.5">
                    {href ? (
                      <Link href={href} className="text-[15px] font-semibold leading-6 text-foreground hover:text-[var(--primary)]">{toText(item.title, "未命名通知")}</Link>
                    ) : (
                      <p className="text-[15px] font-semibold leading-6 text-foreground">{toText(item.title, "未命名通知")}</p>
                    )}
                    {optionalText(item.body) ? <p className="prose-fragment mt-1 text-sm leading-6 text-muted-foreground">{toText(item.body)}</p> : null}
                  </div>
                  {reason ? (
                    <p className={cn("mt-2 rounded-lg px-3 py-2 text-xs leading-5", isError ? "border border-[color-mix(in_oklab,var(--warning)_28%,var(--border))] bg-[color-mix(in_oklab,var(--warning)_7%,var(--card))] text-foreground/85" : "bg-muted/50 text-muted-foreground")}>
                      {isError ? "投递异常 / 延迟原因：" : "原因："}{reason}
                    </p>
                  ) : null}
                  {optionalText(item.scheduledFor ?? item.scheduled_for) || optionalText(item.nextAttemptAt ?? item.next_attempt_at) ? (
                    <p className="mt-1.5 text-xs text-muted-foreground">
                      {item.nextAttemptAt || item.next_attempt_at ? `下次尝试 ${fmtDateTime(item.nextAttemptAt ?? item.next_attempt_at)}` : `计划投递 ${fmtDateTime(item.scheduledFor ?? item.scheduled_for)}`}
                    </p>
                  ) : null}
                  {href ? (
                    <div className="mt-2.5 flex flex-wrap gap-3 text-xs">
                      <Link href={href} className="link">{itemKind === "todo" ? "打开任务" : "查看事件"}</Link>
                    </div>
                  ) : null}
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}
    </PageStack>
  );
}
