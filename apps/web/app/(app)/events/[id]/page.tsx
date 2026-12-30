"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  ArrowLeft,
  Bookmark,
  BookmarkCheck,
  Clock3,
  Flag,
  RefreshCw,
} from "lucide-react";
import { useSession } from "@/components/providers";
import {
  Card,
  CardContent,
  toast,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EvidenceDrawer } from "@/components/ui/evidence-drawer";
import {
  EmptyState,
  ErrorState,
  InlineAlert,
  LoadingState,
  VerificationBadge,
} from "@/components/ui/feedback";
import { PageHeader, PageStack, PageWithAside } from "@/components/ui/page";
import { isApiError, toApiError, withQuery } from "@/lib/api";
import { useEventActions } from "@/lib/event-actions";
import { fmtDateTime, fmtNumber } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import {
  eventOriginCount,
  eventSourceCount,
  eventSummary,
  eventTitle,
  normalizeEvents,
  optionalText,
  toRecord,
} from "@/lib/normalize";
import { CommentsCard } from "./_components/comments-card";
import { CorrectionsDrawer } from "./_components/corrections-drawer";
import { AiAnalysisCard } from "./_components/ai-analysis-card";
import { EventAside } from "./_components/event-aside";
import { FactsCard } from "./_components/facts-card";
import { ImpactsCard } from "./_components/impacts-card";
import { RevisionsCard } from "./_components/revisions-card";
import { TasksCard } from "./_components/tasks-card";
import { parseEventDetail } from "./detail-utils";

const ACTION_LABELS: Record<string, string> = {
  price_change: "价格调整",
  product_launch: "产品发布",
  model_release: "模型发布",
  official_release: "正式发布",
  funding: "融资",
  partnership: "合作",
  acquisition: "并购",
  hiring: "招聘",
  research: "研究进展",
  policy: "政策",
  outage: "服务中断",
};

export default function EventDetailPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const rawParam = params?.id;
  const paramValue = Array.isArray(rawParam) ? rawParam[0] : rawParam ?? "";
  const eventId = useMemo(() => {
    try {
      return decodeURIComponent(paramValue);
    } catch {
      return paramValue;
    }
  }, [paramValue]);

  const { scopeId, scopes } = useSession();
  const actions = useEventActions();
  const [evidenceOpen, setEvidenceOpen] = useState(false);
  const [selectedEvidenceId, setSelectedEvidenceId] = useState<string | null>(null);
  const [correctionOpen, setCorrectionOpen] = useState(false);

  const detailQuery = useApi<unknown>(eventId ? `/events/${encodeURIComponent(eventId)}` : null);
  const detail = useMemo(() => parseEventDetail(detailQuery.data), [detailQuery.data]);
  const detailRoot = toRecord(detailQuery.data);
  const impactReason = optionalText(detailRoot.impactReason ?? detailRoot.impact_reason);

  const inlineRelated = detail?.related ?? [];
  const detailScope = optionalText(detail?.event.scopeId ?? detail?.event.scope_id) ?? scopeId;
  const peersQuery = useApi<unknown>(
    detail && inlineRelated.length === 0 && eventId
      ? withQuery("/events", {
          limit: 20,
          sort: "latest",
          ...(detailScope ? { scopeId: detailScope } : {}),
        })
      : null,
  );
  const peers = useMemo(() => {
    const list = inlineRelated.length > 0 ? inlineRelated : normalizeEvents(peersQuery.data);
    const seen = new Set<string>();
    return list.filter((item) => {
      if (!item.id || item.id === eventId || seen.has(item.id)) return false;
      seen.add(item.id);
      return true;
    });
  }, [inlineRelated, peersQuery.data, eventId]);

  useEffect(() => {
    setEvidenceOpen(false);
    setSelectedEvidenceId(null);
    setCorrectionOpen(false);
    window.scrollTo({ top: 0, behavior: "auto" });
  }, [eventId]);

  useEffect(() => {
    if (!eventId || detail?.currentRev === undefined) return;
    const timer = window.setTimeout(() => {
      void actions.markRead(eventId, detail.currentRev);
    }, 3000);
    return () => window.clearTimeout(timer);
  }, [eventId, detail?.currentRev, actions.markRead]);

  useEffect(() => {
    const handleNavigate = (event: Event) => {
      const direction = (event as CustomEvent<{ direction?: string }>).detail?.direction;
      if (!eventId) return;
      if (peers.length === 0) {
        toast.info("没有更多相关事件");
        return;
      }
      const currentIndex = peers.findIndex((peer) => peer.id === eventId);
      let targetIndex: number;
      if (currentIndex === -1) {
        targetIndex = direction === "prev" ? peers.length - 1 : 0;
      } else {
        targetIndex = currentIndex + (direction === "prev" ? -1 : 1);
      }
      const target = peers[targetIndex];
      if (!target) {
        toast.info(direction === "prev" ? "已经是第一条相关事件" : "已经是最后一条相关事件");
        return;
      }
      router.push(`/events/${encodeURIComponent(target.id)}`);
    };
    const handleFavorite = () => {
      if (!eventId || actions.busyId) return;
      void actions.toggleFavorite(eventId);
    };
    window.addEventListener("fsr:navigate", handleNavigate);
    window.addEventListener("fsr:favorite", handleFavorite);
    return () => {
      window.removeEventListener("fsr:navigate", handleNavigate);
      window.removeEventListener("fsr:favorite", handleFavorite);
    };
  }, [eventId, peers, actions, router]);

  const openEvidence = (evidenceId: string) => {
    setSelectedEvidenceId(evidenceId);
    setEvidenceOpen(true);
  };

  const reloadAfterAction = () => {
    detailQuery.refresh();
    if (eventId && detail?.currentRev !== undefined) {
      void actions.markRead(eventId, detail.currentRev);
    }
  };

  if (!detail && detailQuery.loading) {
    return (
      <PageStack>
        <Link href="/feed" className="link inline-flex w-fit items-center gap-1.5 text-sm">
          <ArrowLeft className="size-3.5" aria-hidden="true" />
          返回动态
        </Link>
        <LoadingState label="正在读取事件、事实与证据…" rows={6} />
        <LoadingState label="正在整理讨论与任务…" rows={4} />
      </PageStack>
    );
  }

  if (!detail && detailQuery.error) {
    return (
      <PageStack>
        <Link href="/feed" className="link inline-flex w-fit items-center gap-1.5 text-sm">
          <ArrowLeft className="size-3.5" aria-hidden="true" />
          返回动态
        </Link>
        <ErrorState error={detailQuery.error} onRetry={() => detailQuery.refresh()} />
      </PageStack>
    );
  }

  if (!detail) {
    return (
      <EmptyState
        title="内容不可用或无权访问"
        description="请确认链接是否正确，或返回动态查看其他事件。"
        action={
          <Link href="/feed" className="link text-sm">
            返回动态
          </Link>
        }
      />
    );
  }

  const event = detail.event;
  const favorite = actions.isFavorite(eventId);
  const readLater = actions.isReadLater(eventId);
  const busy = actions.busyId === eventId;
  const activeScope =
    scopes.find((scope) => scope.id === (optionalText(event.scopeId ?? event.scope_id) ?? scopeId))?.name;
  const firstPublishedAt = event.firstPublishedAt ?? event.first_published_at ?? event.publishedAt;
  const verification = event.verification;
  const summary = eventSummary(event);
  const actionRaw = optionalText(event.action);
  const actionText = actionRaw ? ACTION_LABELS[actionRaw] ?? actionRaw : undefined;
  const subjectParts = [optionalText(event.subject), actionText].filter(Boolean).join(" · ");
  const refreshFailed = Boolean(detailQuery.error);
  const refreshError = isApiError(detailQuery.error)
    ? detailQuery.error
    : detailQuery.error
      ? toApiError(detailQuery.error)
      : null;

  return (
    <>
      <PageWithAside
        asideTitle="事件信息与结论"
        aside={
          <EventAside
            detail={detail}
            peers={peers}
            scopeLabel={activeScope}
          />
        }
      >
        <Link href="/feed" className="link inline-flex w-fit items-center gap-1.5 text-sm">
          <ArrowLeft className="size-3.5" aria-hidden="true" />
          返回动态
        </Link>

        <PageHeader
          eyebrow={
            <>
              <span className="size-1.5 rounded-full bg-[var(--primary)]" aria-hidden="true" />
              事件详情
              {subjectParts ? <span className="font-normal normal-case tracking-normal">· {subjectParts}</span> : null}
            </>
          }
          title={eventTitle(event)}
          description={summary || undefined}
          actions={
            <>
              <Button
                variant={favorite ? "primary" : "secondary"}
                size="sm"
                className="h-9"
                onClick={() => void actions.toggleFavorite(eventId)}
                disabled={busy}
                aria-pressed={favorite}
              >
                {favorite ? (
                  <BookmarkCheck className="size-3.5" aria-hidden="true" />
                ) : (
                  <Bookmark className="size-3.5" aria-hidden="true" />
                )}
                {favorite ? "已收藏" : "收藏"}
              </Button>
              <Button
                variant={readLater ? "primary" : "secondary"}
                size="sm"
                className="h-9"
                onClick={() => void actions.toggleReadLater(eventId)}
                disabled={busy}
                aria-pressed={readLater}
              >
                <Clock3 className="size-3.5" aria-hidden="true" />
                {readLater ? "已加入稍后读" : "稍后读"}
              </Button>
              <Button
                variant="secondary"
                size="sm"
                className="h-9"
                onClick={() => setCorrectionOpen(true)}
              >
                <Flag className="size-3.5" aria-hidden="true" />
                纠错
              </Button>
            </>
          }
          meta={
            <>
              <VerificationBadge value={verification} />
              {activeScope ? <span>范围：{activeScope}</span> : null}
              <span>首次发布 {fmtDateTime(firstPublishedAt)}</span>
              <span className="num">来源 {fmtNumber(eventSourceCount(event))}</span>
              <span className="num">独立出处 {fmtNumber(eventOriginCount(event))}</span>
              {detail.currentRev ? <span className="num">版本 v{detail.currentRev}</span> : null}
            </>
          }
        />

        {refreshFailed && refreshError ? (
          <InlineAlert
            variant="warning"
            title="刷新失败，以下显示的是上次内容"
            action={
              <Button variant="secondary" size="sm" onClick={() => detailQuery.refresh()}>
                <RefreshCw className="size-3.5" aria-hidden="true" />
                重试刷新
              </Button>
            }
          >
            {refreshError.message}
          </InlineAlert>
        ) : null}

        {verification === "disputed" ? (
          <InlineAlert variant="warning" title="存在分歧">
            不同来源对关键事实给出不一致的说法。以下并列保留双方证据与适用条件，确认前请勿将单一说法作为结论依据。
          </InlineAlert>
        ) : null}

        {verification === "withdrawn" || event.status === "withdrawn" ? (
          <InlineAlert variant="danger" title="该事件已撤回">
            旧版信息不再作为有效结论依据；仍可查看历史修订与相关记录，请以有效替代版本为准。
          </InlineAlert>
        ) : null}

        <FactsCard
          facts={detail.facts}
          evidence={detail.evidence}
          onOpenEvidence={openEvidence}
        />

        <AiAnalysisCard
          eventId={eventId}
          evidence={detail.evidence}
          onOpenEvidence={openEvidence}
        />

        <ImpactsCard
          eventId={eventId}
          scopeId={optionalText(event.scopeId ?? event.scope_id) ?? scopeId}
          impacts={detail.impacts}
          reason={impactReason}
          onGenerated={reloadAfterAction}
        />

        <RevisionsCard revisions={detail.revisions} currentRev={detail.currentRev} />

        <CommentsCard
          eventId={eventId}
          comments={detail.comments}
          onPosted={reloadAfterAction}
        />

        <TasksCard
          eventId={eventId}
          scopeId={optionalText(event.scopeId ?? event.scope_id) ?? scopeId}
          tasks={detail.tasks}
          evidence={detail.evidence}
          onChanged={reloadAfterAction}
        />

        <Card size="compact" className="border-dashed bg-card/60">
          <CardContent className="flex flex-wrap items-center justify-between gap-3 px-4 py-2 text-xs text-muted-foreground sm:px-5">
            <span>
              快捷键：<span className="keycap">J</span> <span className="keycap">K</span> 切换相关事件，
              <span className="keycap">S</span> 收藏，<span className="keycap">Esc</span> 返回
            </span>
            <span className="num">证据版本与当前修订保持可追溯</span>
          </CardContent>
        </Card>
      </PageWithAside>

      <EvidenceDrawer
        open={evidenceOpen}
        onOpenChange={setEvidenceOpen}
        evidence={detail.evidence}
        selectedId={selectedEvidenceId}
        onSelect={setSelectedEvidenceId}
      />

      <CorrectionsDrawer
        open={correctionOpen}
        onOpenChange={setCorrectionOpen}
        eventId={eventId}
        evidence={detail.evidence}
        expectedVersion={detail.currentRev}
        onSubmitted={reloadAfterAction}
      />
    </>
  );
}
