"use client";

import Link from "next/link";
import { AlertTriangle, CheckCircle2, Info, Link2 } from "lucide-react";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/beui";
import { VerificationBadge } from "@/components/ui/feedback";
import { fmtDateTime, fmtNumber, fmtScore } from "@/lib/format";
import { eventOriginCount, eventScore, eventSourceCount, eventTitle, optionalText, toText, type EventItem } from "@/lib/normalize";
import type { EventDetailData } from "../detail-utils";

function InfoRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-[11px] leading-4 text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 break-words text-sm leading-5 text-foreground">{children}</dd>
    </div>
  );
}

export function EventAside({
  detail,
  peers,
  scopeLabel,
}: {
  detail: EventDetailData;
  peers: EventItem[];
  scopeLabel?: string;
}) {
  const event = detail.event;
  const score = eventScore(event);
  const classification = toText(event.classification);
  const occurredAt = event.occurredAt ?? event.occurred_at;
  const occurredEstimated = Boolean(event.occurredEstimated ?? event.occurred_estimated);
  const effectiveAt = event.effectiveAt ?? event.effective_at;
  const firstPublishedAt = event.firstPublishedAt ?? event.first_published_at ?? event.publishedAt;
  const scoringVersion = optionalText(event.scoringVersion ?? event.scoring_version);
  const subjects = [optionalText(event.subject), optionalText(event.action), optionalText(event.object)]
    .filter(Boolean)
    .join(" · ");

  return (
    <>
      <Card size="compact" className="gap-3.5">
        <CardHeader className="flex-row items-center gap-2 px-4">
          <Info className="size-4 text-[var(--primary)]" aria-hidden="true" />
          <CardTitle as="h2" className="text-sm font-semibold">
            事件信息
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3 px-4">
          <dl className="grid grid-cols-2 gap-x-4 gap-y-3">
            <InfoRow label="核验状态">
              <VerificationBadge value={event.verification} />
            </InfoRow>
            <InfoRow label="重要性评分">
              <span className="num">{score === null ? "—" : fmtScore(score)}</span>
            </InfoRow>
            <InfoRow label="来源报道">
              <span className="num">{fmtNumber(eventSourceCount(event))}</span>
            </InfoRow>
            <InfoRow label="独立出处">
              <span className="num">{fmtNumber(eventOriginCount(event))}</span>
            </InfoRow>
            <InfoRow label="已入库证据">
              <span className="num">{detail.evidence.length}</span>
            </InfoRow>
            <InfoRow label="当前版本">
              <span className="num">{detail.currentRev ? `v${detail.currentRev}` : "—"}</span>
            </InfoRow>
            <InfoRow label="发生时间">
              <span className="num">{fmtDateTime(occurredAt)}</span>
              {occurredEstimated ? <span className="ml-1 text-[11px] text-muted-foreground">估计</span> : null}
            </InfoRow>
            <InfoRow label="生效时间">
              <span className="num">{fmtDateTime(effectiveAt)}</span>
            </InfoRow>
            <InfoRow label="首次发布">
              <span className="num">{fmtDateTime(firstPublishedAt)}</span>
            </InfoRow>
            <InfoRow label="读者范围">
              {scopeLabel ?? (optionalText(event.scopeId ?? event.scope_id) || "—")}
            </InfoRow>
            <InfoRow label="密级">
              {classification === "restricted" ? "受限" : classification === "internal" ? "内部" : classification || "—"}
            </InfoRow>
            <InfoRow label="评分口径">
              {scoringVersion ? `v${scoringVersion.replace(/^v/i, "")}` : "—"}
            </InfoRow>
          </dl>
          {subjects ? (
            <p className="border-t border-border/70 pt-3 text-xs leading-5 text-muted-foreground">
              规范对象：{subjects}
            </p>
          ) : null}
        </CardContent>
      </Card>

      <Card size="compact" className="gap-3">
        <CardHeader className="flex-row items-center gap-2 px-4">
          <AlertTriangle className="size-4 text-[var(--warning)]" aria-hidden="true" />
          <CardTitle as="h2" className="text-sm font-semibold">
            待验证
          </CardTitle>
        </CardHeader>
        <CardContent className="px-4">
          {detail.unresolved.length > 0 ? (
            <ul className="space-y-2">
              {detail.unresolved.map((item, index) => (
                <li key={`${item}-${index}`} className="flex gap-2 text-sm leading-6 text-foreground/85">
                  <span className="mt-2 size-1 shrink-0 rounded-full bg-[var(--warning)]" aria-hidden="true" />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm leading-6 text-muted-foreground">暂无待验证项。</p>
          )}
        </CardContent>
      </Card>

      <Card size="compact" className="gap-3">
        <CardHeader className="flex-row items-center gap-2 px-4">
          <CheckCircle2 className="size-4 text-[var(--success)]" aria-hidden="true" />
          <CardTitle as="h2" className="text-sm font-semibold">
            已有结论
          </CardTitle>
        </CardHeader>
        <CardContent className="px-4">
          {detail.conclusions.length > 0 ? (
            <ul className="space-y-2">
              {detail.conclusions.map((item, index) => (
                <li key={`${item}-${index}`} className="quote-block text-sm leading-6">
                  {item}
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm leading-6 text-muted-foreground">暂无已形成结论。</p>
          )}
        </CardContent>
      </Card>

      {peers.length > 0 ? (
        <Card size="compact" className="gap-3">
          <CardHeader className="flex-row items-center gap-2 px-4">
            <Link2 className="size-4 text-muted-foreground" aria-hidden="true" />
            <CardTitle as="h2" className="text-sm font-semibold">
              相关事件
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-1 px-3">
            {peers.slice(0, 5).map((peer) => (
              <Link
                key={peer.id}
                href={`/events/${encodeURIComponent(peer.id)}`}
                className="block rounded-lg px-2 py-2 transition-colors hover:bg-muted"
              >
                <span className="line-clamp-2 text-sm font-medium leading-5 text-foreground">
                  {eventTitle(peer)}
                </span>
                <span className="mt-1 flex items-center gap-2">
                  <VerificationBadge value={peer.verification} />
                </span>
              </Link>
            ))}
          </CardContent>
        </Card>
      ) : null}
    </>
  );
}
