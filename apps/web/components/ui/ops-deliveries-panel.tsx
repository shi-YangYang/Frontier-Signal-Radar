"use client";

import { useMemo, useState } from "react";
import { Inbox, RotateCcw } from "lucide-react";
import { Card, CardContent, toast } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import {
  EmptyState,
  ErrorState,
  InlineAlert,
  LoadingState,
  StatusBadge,
} from "@/components/ui/feedback";
import { FieldSelect } from "@/components/ui/form";
import { SectionHeading, Toolbar } from "@/components/ui/page";
import { post, toApiError, withQuery, type ApiError } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import {
  listOf,
  optionalNumber,
  optionalText,
  toText,
  type AnyRecord,
} from "@/lib/normalize";

const DELIVERIES_PATH = withQuery("/ops/deliveries", {
  state: "failed,retry_wait,dead,unknown",
  limit: 50,
});
const RETRYABLE_STATES = new Set(["failed", "retry_wait", "dead"]);
const FILTER_OPTIONS = [
  { value: "all", label: "全部异常" },
  { value: "failed", label: "失败（failed）" },
  { value: "retry_wait", label: "等待重试（retry_wait）" },
  { value: "dead", label: "死信（dead）" },
  { value: "unknown", label: "结果未知（unknown）" },
];

export function OpsDeliveriesPanel({
  refreshKey,
  onChanged,
}: {
  refreshKey: number;
  onChanged?: () => void;
}) {
  const deliveriesQuery = useApi<unknown>(DELIVERIES_PATH, { refreshKey });
  const deliveries = useMemo(() => listOf(deliveriesQuery.data), [deliveriesQuery.data]);
  const [stateFilter, setStateFilter] = useState("all");
  const [retryingId, setRetryingId] = useState<string | null>(null);
  const [actionError, setActionError] = useState<ApiError | null>(null);

  const filtered = useMemo(
    () =>
      stateFilter === "all"
        ? deliveries
        : deliveries.filter((delivery) => toText(delivery.state).toLowerCase() === stateFilter),
    [deliveries, stateFilter],
  );

  const retryDelivery = async (delivery: AnyRecord) => {
    const id = toText(delivery.id);
    const state = toText(delivery.state).toLowerCase();
    if (!id || retryingId || !RETRYABLE_STATES.has(state)) return;
    setRetryingId(id);
    setActionError(null);
    try {
      await post(`/deliveries/${encodeURIComponent(id)}/retry`, {});
      toast.success("已提交重试");
      deliveriesQuery.refresh();
      onChanged?.();
    } catch (err) {
      setActionError(toApiError(err));
    } finally {
      setRetryingId(null);
    }
  };

  return (
    <section className="page-stack" aria-labelledby="ops-deliveries-heading">
      <SectionHeading
        id="ops-deliveries-heading"
        title="投递重试"
        meta={deliveriesQuery.data ? `${deliveries.length} 条` : undefined}
        action={
          <Button
            variant="ghost"
            size="sm"
            onClick={deliveriesQuery.refresh}
            disabled={deliveriesQuery.loading}
          >
            刷新
          </Button>
        }
      />
      <Toolbar>
        <div className="flex w-full flex-wrap items-center gap-2">
          <span className="text-xs text-muted-foreground">状态</span>
          <div className="w-[180px]">
            <FieldSelect
              value={stateFilter}
              onValueChange={setStateFilter}
              options={FILTER_OPTIONS}
              ariaLabel="投递状态筛选"
            />
          </div>
          {stateFilter !== "all" ? (
            <Button variant="ghost" size="sm" onClick={() => setStateFilter("all")}>
              清除筛选
            </Button>
          ) : null}
        </div>
      </Toolbar>

      {actionError ? (
        <InlineAlert variant="danger" title="投递重试未完成">
          {actionError.message || "请稍后重试。"}
        </InlineAlert>
      ) : null}

      {deliveriesQuery.loading && !deliveriesQuery.data ? (
        <LoadingState label="正在读取异常投递…" rows={3} />
      ) : deliveriesQuery.error && !deliveriesQuery.data ? (
        <ErrorState error={deliveriesQuery.error} compact onRetry={deliveriesQuery.refresh} />
      ) : deliveriesQuery.error ? (
        <InlineAlert variant="warning" title="刷新失败，显示的是上次内容">
          {deliveriesQuery.error.message}
        </InlineAlert>
      ) : null}

      {deliveriesQuery.data && deliveries.length === 0 ? (
        <EmptyState
          icon={Inbox}
          title="暂无异常投递"
          description="失败、等待重试、死信或结果未知的投递会出现在这里。"
        />
      ) : deliveriesQuery.data && filtered.length === 0 ? (
        <p className="rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted-foreground">
          当前状态没有投递记录。
        </p>
      ) : filtered.length > 0 ? (
        <Card size="compact" className="gap-0 py-1">
          <CardContent className="divide-y divide-border px-4 sm:px-5">
            {filtered.map((delivery, index) => {
              const id = toText(delivery.id, `delivery-${index}`);
              const state = toText(delivery.state, "unknown").toLowerCase();
              const retryable = RETRYABLE_STATES.has(state);
              const kind = toText(delivery.kind, "—");
              const targetKey = optionalText(delivery.targetKey ?? delivery.target_key);
              const recipient = optionalText(
                delivery.recipientUserId ?? delivery.recipient_user_id,
              );
              const eventId = optionalText(delivery.eventId ?? delivery.event_id);
              const attempts = optionalNumber(
                delivery.attemptCount ?? delivery.attempt_count,
              );
              const lastError = optionalText(delivery.lastError ?? delivery.last_error);
              const nextAttemptAt = delivery.nextAttemptAt ?? delivery.next_attempt_at;
              const createdAt = delivery.createdAt ?? delivery.created_at;
              return (
                <article key={id} className="py-3.5">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0 space-y-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <StatusBadge kind="delivery" value={state} />
                        <span className="chip">{kind}</span>
                        <span className="num text-[11px] text-muted-foreground">
                          {id} · {state}
                        </span>
                      </div>
                      <p className="break-all text-xs leading-5 text-foreground/85">
                        <span className="text-muted-foreground">目标</span> {targetKey ?? "—"} ·{" "}
                        <span className="text-muted-foreground">收件人</span> {recipient ?? "—"} ·{" "}
                        <span className="text-muted-foreground">事件</span> {eventId ?? "—"}
                      </p>
                    </div>
                    {state === "unknown" ? (
                      <span className="text-xs font-medium leading-5 text-[var(--warning)]">
                        结果未知，禁止盲重试
                      </span>
                    ) : retryable ? (
                      <Button
                        variant="secondary"
                        size="sm"
                        onClick={() => void retryDelivery(delivery)}
                        disabled={retryingId !== null}
                      >
                        <RotateCcw className="size-3.5" aria-hidden="true" />
                        {retryingId === id ? "重试中…" : "重试"}
                      </Button>
                    ) : null}
                  </div>
                  <dl className="mt-2 grid gap-x-4 gap-y-1 text-xs leading-5 sm:grid-cols-3">
                    <div>
                      <dt className="inline text-muted-foreground">尝试次数：</dt>
                      <dd className="num inline text-foreground/85">{attempts ?? "—"}</dd>
                    </div>
                    <div>
                      <dt className="inline text-muted-foreground">下次尝试：</dt>
                      <dd className="num inline text-foreground/85">
                        {fmtDateTime(nextAttemptAt)}
                      </dd>
                    </div>
                    <div>
                      <dt className="inline text-muted-foreground">创建时间：</dt>
                      <dd className="num inline text-foreground/85">{fmtDateTime(createdAt)}</dd>
                    </div>
                    <div className="sm:col-span-3">
                      <dt className="inline text-muted-foreground">最近错误：</dt>
                      <dd className="inline break-words text-foreground/85">
                        {lastError ?? "—"}
                      </dd>
                    </div>
                  </dl>
                </article>
              );
            })}
          </CardContent>
        </Card>
      ) : null}
    </section>
  );
}
