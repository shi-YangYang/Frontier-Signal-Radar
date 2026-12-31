"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { Activity, ExternalLink, Inbox, RefreshCw } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, InlineAlert, LoadingState, StatusBadge } from "@/components/ui/feedback";
import { PageHeader, PageStack, SectionHeading } from "@/components/ui/page";
import { post, toApiError, type ApiError } from "@/lib/api";
import { fmtDateTime, fmtRelative, safeExternalUrl } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { contentChannelLabel } from "@/lib/labels";
import { listOf, optionalNumber, optionalText, toBool, toRecord, toText } from "@/lib/normalize";

function statusTone(status: unknown): "success" | "warning" | "danger" | "neutral" | "info" {
  const value = toText(status).toLowerCase();
  if (["succeeded", "ok", "active"].includes(value)) return "success";
  if (["queued", "running", "skipped"].includes(value)) return "info";
  if (["failed", "error"].includes(value)) return "danger";
  return "neutral";
}

function statusLabel(status: unknown): string {
  const value = toText(status).toLowerCase();
  const labels: Record<string, string> = {
    succeeded: "成功",
    failed: "失败",
    error: "异常",
    running: "进行中",
    queued: "排队中",
    skipped: "已跳过",
    active: "已启用",
  };
  return labels[value] ?? value ?? "—";
}

function messageSummary(record: Record<string, unknown>): string {
  const summary = optionalText(record.summary);
  if (summary) return summary;
  const content = optionalText(record.content);
  if (!content) return "";
  return content.length > 240 ? `${content.slice(0, 240)}…` : content;
}

export default function PollingPage() {
  const [refreshKey, setRefreshKey] = useState(0);
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState<ApiError | null>(null);
  const [runMessage, setRunMessage] = useState<string | null>(null);
  const query = useApi<unknown>(`/polling/overview?limit=30&messageLimit=30&_=${refreshKey}`, {
    refreshKey,
  });

  useEffect(() => {
    const timer = window.setInterval(() => setRefreshKey((value) => value + 1), 8000);
    return () => window.clearInterval(timer);
  }, []);

  const data = useMemo(() => toRecord(query.data), [query.data]);
  const environment = useMemo(() => toRecord(data.environment), [data]);
  const summary = useMemo(() => toRecord(data.summary), [data]);
  const messages = useMemo(() => listOf<Record<string, unknown>>(data.recentMessages), [data]);
  const polls = useMemo(() => listOf<Record<string, unknown>>(data.recentPolls), [data]);
  const canRun = toBool(data.canRun);
  const isProduction = toBool(environment.isProduction);
  const envLabel = optionalText(environment.label) ?? toText(environment.name, "未知环境");
  const sourcesTotal = optionalNumber(summary.sourcesTotal) ?? 0;
  const sourcesActive = optionalNumber(summary.sourcesActive) ?? 0;
  const sourcesError = optionalNumber(summary.sourcesError) ?? 0;
  const sourcesPaused = optionalNumber(summary.sourcesPaused) ?? 0;
  const messagesTotal = optionalNumber(summary.messagesTotal) ?? 0;
  const messagesToday = optionalNumber(summary.messagesToday) ?? 0;
  const lastPollAt = optionalText(summary.lastPollAt);
  const lastSuccessAt = optionalText(summary.lastSuccessAt);

  const refresh = () => setRefreshKey((value) => value + 1);

  const runNow = async () => {
    if (running) return;
    setRunning(true);
    setRunError(null);
    setRunMessage(null);
    try {
      const result = await post<Record<string, unknown>>("/polling/run", { limit: 2 });
      const results = listOf<Record<string, unknown>>(toRecord(result.data).results);
      const created = results.reduce((sum, item) => sum + (optionalNumber(item.createdPosts) ?? 0), 0);
      const fetched = results.reduce((sum, item) => sum + (optionalNumber(item.fetched) ?? 0), 0);
      const failed = results.filter((item) => toText(item.status) === "failed").length;
      const summaryText = results.length
        ? `本轮轮询 ${results.length} 个来源：抓取 ${fetched} 条，新增 ${created} 条${failed ? `，${failed} 个失败` : ""}。`
        : "当前没有可轮询的启用来源。";
      setRunMessage(summaryText);
      refresh();
    } catch (error) {
      setRunError(toApiError(error));
    } finally {
      setRunning(false);
    }
  };

  return (
    <PageStack>
      <PageHeader
        eyebrow="情报采集"
        title="来源状态"
        actions={
          <>
            <Button variant="secondary" size="sm" className="h-9" onClick={refresh} disabled={query.loading}>
              <RefreshCw className={query.loading ? "size-3.5 animate-spin" : "size-3.5"} aria-hidden="true" />
              刷新
            </Button>
            {canRun ? (
              <Button size="sm" className="h-9" onClick={() => void runNow()} disabled={running}>
                <RefreshCw className={running ? "size-3.5 animate-spin" : "size-3.5"} aria-hidden="true" />
                {running ? "正在轮询…" : "立即轮询"}
              </Button>
            ) : null}
          </>
        }
      />

      {runError ? (
        <InlineAlert variant="danger" title="轮询未完成">
          {runError.message || "请稍后重试。"}
        </InlineAlert>
      ) : null}
      {runMessage ? <InlineAlert variant="success" title="轮询完成">{runMessage}</InlineAlert> : null}

      {query.loading && !query.data ? (
        <LoadingState label="正在读取轮询状态…" rows={5} />
      ) : query.error && !query.data ? (
        <ErrorState error={query.error} title="轮询状态暂时无法加载" onRetry={query.refresh} />
      ) : (
        <>
          <Card size="compact" className="gap-3">
            <CardContent className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-5">
              <div className="flex flex-wrap items-center gap-2">
                <StatusBadge tone={isProduction ? "success" : "info"} label={envLabel} showIcon={false} />
                <span className="text-sm text-muted-foreground">
                  启用来源 {sourcesActive} / {sourcesTotal}
                </span>
                {sourcesPaused > 0 ? <span className="chip">已暂停 {sourcesPaused}</span> : null}
                {sourcesError > 0 ? <span className="chip text-destructive">异常 {sourcesError}</span> : null}
              </div>
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
                <span>上次轮询：{lastPollAt ? fmtRelative(lastPollAt) : "暂无"}</span>
                <span>上次成功：{lastSuccessAt ? fmtRelative(lastSuccessAt) : "暂无"}</span>
              </div>
            </CardContent>
          </Card>

          <section className="grid grid-cols-2 gap-2.5 lg:grid-cols-4" aria-label="轮询概览">
            <Card size="compact" className="py-3.5">
              <CardContent className="px-4">
                <p className="text-xs text-muted-foreground">启用来源</p>
                <p className="num mt-1.5 text-2xl font-semibold text-foreground">{sourcesActive}</p>
                <p className="mt-1 text-xs text-muted-foreground">共 {sourcesTotal} 个</p>
              </CardContent>
            </Card>
            <Card size="compact" className="py-3.5">
              <CardContent className="px-4">
                <p className="text-xs text-muted-foreground">已接收消息</p>
                <p className="num mt-1.5 text-2xl font-semibold text-foreground">{messagesTotal}</p>
                <p className="mt-1 text-xs text-muted-foreground">全部来源</p>
              </CardContent>
            </Card>
            <Card size="compact" className="py-3.5">
              <CardContent className="px-4">
                <p className="text-xs text-muted-foreground">24 小时新增</p>
                <p className="num mt-1.5 text-2xl font-semibold text-foreground">{messagesToday}</p>
                <p className="mt-1 text-xs text-muted-foreground">最近一天</p>
              </CardContent>
            </Card>
            <Card size="compact" className="py-3.5">
              <CardContent className="px-4">
                <p className="text-xs text-muted-foreground">异常来源</p>
                <p className={sourcesError > 0 ? "num mt-1.5 text-2xl font-semibold text-destructive" : "num mt-1.5 text-2xl font-semibold text-foreground"}>
                  {sourcesError}
                </p>
                <p className="mt-1 text-xs text-muted-foreground">需检查</p>
              </CardContent>
            </Card>
          </section>

          {sourcesTotal === 0 ? (
            <Card size="compact" className="gap-3">
              <CardHeader className="px-4 sm:px-5">
                <CardTitle as="h2" className="text-base font-semibold">尚未启用来源</CardTitle>
              </CardHeader>
              <CardContent className="flex flex-wrap items-center gap-2 px-4 sm:px-5">
                {canRun ? (
                  <Button size="sm" onClick={() => void runNow()} disabled={running}>
                    <RefreshCw className="size-3.5" aria-hidden="true" />
                    启用全部来源并轮询
                  </Button>
                ) : null}
                <Link href="/admin/sources" className="link text-sm">来源管理</Link>
              </CardContent>
            </Card>
          ) : null}

          <section className="space-y-3" aria-labelledby="polling-messages-heading">
            <SectionHeading
              id="polling-messages-heading"
              title="最近收到的消息"
              meta={messages.length > 0 ? `${messages.length} 条` : undefined}
              action={<Link href="/feed" className="link text-sm">打开动态</Link>}
            />
            {messages.length === 0 ? (
              <EmptyState
                icon={Inbox}
                title="还没有收到消息"
                action={
                  canRun ? (
                    <Button size="sm" onClick={() => void runNow()} disabled={running}>
                      <RefreshCw className={running ? "size-3.5 animate-spin" : "size-3.5"} aria-hidden="true" />
                      {running ? "正在轮询…" : "立即轮询"}
                    </Button>
                  ) : undefined
                }
              />
            ) : (
              <div className="space-y-2">
                {messages.map((message, index) => {
                  const title = toText(message.title, "未命名消息");
                  const sourceName = toText(message.sourceName, "未知来源");
                  const channel = optionalText(message.channel);
                  const summaryText = messageSummary(message);
                  const href = safeExternalUrl(message.url ?? message.canonicalUrl);
                  const observedAt = optionalText(message.observedAt) ?? optionalText(message.publishedAt);
                  return (
                    <Card key={toText(message.id, `message-${index}`)} size="compact" className="py-3">
                      <CardContent className="flex items-start justify-between gap-3 px-4 sm:px-5">
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-muted-foreground">
                            <span className="font-medium text-foreground/75">{sourceName}</span>
                            {channel ? <span className="chip">{contentChannelLabel(channel)}</span> : null}
                            <span>{observedAt ? fmtDateTime(observedAt) : "时间未知"}</span>
                            {toBool(message.isHistorical) ? <span className="chip">历史</span> : null}
                          </div>
                          <p className="mt-1 text-sm font-semibold text-foreground">{title}</p>
                          {summaryText ? (
                            <p className="mt-1 line-clamp-2 text-xs leading-5 text-muted-foreground">{summaryText}</p>
                          ) : null}
                        </div>
                        {href ? (
                          <a
                            href={href}
                            target="_blank"
                            rel="noopener noreferrer"
                            aria-label={`打开原文：${title}`}
                            className="inline-flex size-8 shrink-0 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                          >
                            <ExternalLink className="size-4" aria-hidden="true" />
                          </a>
                        ) : null}
                      </CardContent>
                    </Card>
                  );
                })}
              </div>
            )}
          </section>

          <section className="space-y-3" aria-labelledby="polling-runs-heading">
            <SectionHeading
              id="polling-runs-heading"
              title="最近轮询记录"
              meta={polls.length > 0 ? `${polls.length} 次` : undefined}
            />
            {polls.length === 0 ? (
              <EmptyState icon={Activity} title="还没有轮询记录" />
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>时间</th>
                      <th>来源</th>
                      <th>状态</th>
                      <th>抓取</th>
                      <th>新增</th>
                      <th>质量拒绝</th>
                      <th>说明</th>
                    </tr>
                  </thead>
                  <tbody>
                    {polls.map((poll, index) => {
                      const source = toRecord(poll.source);
                      const counts = toRecord(poll.counts);
                      const fetched = optionalNumber(poll.fetched) ?? optionalNumber(counts.fetched) ?? 0;
                      const created = optionalNumber(poll.createdPosts) ?? optionalNumber(counts.createdPosts) ?? 0;
                      const rejected = optionalNumber(poll.rejectedByQuality) ?? optionalNumber(counts.rejectedByQuality) ?? 0;
                      const pollError = optionalText(poll.error);
                      const when = optionalText(poll.finishedAt) ?? optionalText(poll.startedAt);
                      return (
                        <tr key={toText(poll.id, `poll-${index}`)}>
                          <td className="num whitespace-nowrap text-xs text-muted-foreground">
                            {when ? fmtDateTime(when) : "—"}
                          </td>
                          <td className="text-xs font-medium">{toText(source.name, "未知来源")}</td>
                          <td>
                            <StatusBadge tone={statusTone(poll.status)} label={statusLabel(poll.status)} showIcon={false} />
                          </td>
                          <td className="num text-xs">{fetched}</td>
                          <td className="num text-xs">{created}</td>
                          <td className="num text-xs">{rejected}</td>
                          <td className="max-w-[220px] truncate text-xs text-muted-foreground" title={pollError ?? undefined}>
                            {pollError ?? "—"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </PageStack>
  );
}
