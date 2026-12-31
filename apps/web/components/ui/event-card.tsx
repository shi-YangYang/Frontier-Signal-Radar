"use client";

import Link from "next/link";
import { Bookmark, BookmarkCheck, Flame, Layers, Radio } from "lucide-react";
import {
  CARD_TARGET_CLASS,
  Card,
  CardAction,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { StatusBadge, VerificationBadge } from "@/components/ui/feedback";
import { useEventActions } from "@/lib/event-actions";
import { fmtDateTime, fmtNumber, fmtRelative, fmtScore } from "@/lib/format";
import { contentChannelLabel } from "@/lib/labels";
import {
  eventCreatedOrPublished,
  eventOriginCount,
  eventReasons,
  eventScore,
  eventSourceCount,
  eventSummary,
  eventTitle,
  type EventItem,
} from "@/lib/normalize";
import { cn } from "@/lib/ui";

export function EventCard({
  event,
  rank,
  showSummary = true,
  showFavorite = true,
  favorite: favoriteProp,
  onFavorite,
  footer,
  className,
}: {
  event: EventItem;
  rank?: number;
  showSummary?: boolean;
  showFavorite?: boolean;
  favorite?: boolean;
  onFavorite?: (event: EventItem) => void;
  footer?: React.ReactNode;
  className?: string;
}) {
  const actions = useEventActions();
  const favorite = favoriteProp ?? actions.isFavorite(event.id);
  const busy = actions.busyId === event.id;
  const reasons = eventReasons(event);
  const summary = eventSummary(event);
  const sources = eventSourceCount(event);
  const origins = eventOriginCount(event);
  const score = eventScore(event);
  const timestamp = eventCreatedOrPublished(event);
  const scopeId = typeof event.scopeId === "string" ? event.scopeId : "";
  const channel = typeof event.channel === "string" ? event.channel : "";

  const handleFavorite = () => {
    if (onFavorite) onFavorite(event);
    else void actions.toggleFavorite(event.id);
  };

  return (
    <Card
      size="compact"
      interactive
      className={cn(
        "event-card group relative gap-3 overflow-hidden py-4 transition-[border-color,box-shadow]",
        event.hasUpdate ? "border-[color-mix(in_oklab,var(--primary)_45%,var(--border))]" : "",
        className,
      )}
    >
      <CardHeader className="gap-2 px-4">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          {typeof rank === "number" ? (
            <span className="num inline-flex h-6 min-w-6 items-center justify-center rounded-md bg-foreground/5 px-1.5 text-xs font-semibold text-muted-foreground">
              {String(rank).padStart(2, "0")}
            </span>
          ) : null}
          <VerificationBadge value={event.verification} />
          {typeof event.score === "number" || score !== null ? (
            <span className="chip num" title="重要性评分">
              <Flame className="size-3 text-warning" aria-hidden="true" />
              I {fmtScore(score)}
            </span>
          ) : null}
          {channel ? (
            <span className="chip" title="内容频道">{contentChannelLabel(channel)}</span>
          ) : null}
          {event.hasUpdate ? (
            <span className="chip border-primary/30 text-[var(--primary)]">有更新</span>
          ) : null}
          {event.unread ? (
            <span className="inline-flex items-center gap-1 text-xs font-medium text-[var(--primary)]">
              <span className="size-1.5 rounded-full bg-[var(--primary)]" aria-hidden="true" />
              未读
            </span>
          ) : null}
        </div>
        <Link
          href={`/events/${encodeURIComponent(event.id)}`}
          className={cn(
            "min-w-0 rounded-sm focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-ring",
            CARD_TARGET_CLASS,
          )}
        >
          <CardTitle
            as="h3"
            className="line-clamp-2 text-[15px] font-semibold leading-6 tracking-[-0.005em] text-foreground transition-colors group-hover:text-[var(--primary)]"
          >
            {eventTitle(event)}
          </CardTitle>
        </Link>
        {showFavorite ? (
          <CardAction className="relative z-10">
            <Button
              variant="ghost"
              size="icon"
              onClick={handleFavorite}
              disabled={busy}
              aria-label={favorite ? "取消收藏" : "收藏"}
              aria-pressed={favorite}
              title={favorite ? "取消收藏" : "收藏"}
              data-favorite-trigger
              className={cn(
                "size-8 text-muted-foreground hover:text-[var(--primary)]",
                favorite && "bg-primary/10 text-[var(--primary)]",
              )}
            >
              {favorite ? (
                <BookmarkCheck className="size-4" aria-hidden="true" />
              ) : (
                <Bookmark className="size-4" aria-hidden="true" />
              )}
            </Button>
          </CardAction>
        ) : null}
      </CardHeader>

      <CardContent className="space-y-2.5 px-4">
        {showSummary && summary ? (
          <p className="line-clamp-2 text-sm leading-6 text-muted-foreground">{summary}</p>
        ) : null}

        {reasons.length ? (
          <div className="flex flex-wrap items-center gap-1.5">
            {reasons.slice(0, 4).map((reason) => (
              <span key={reason} className="chip">
                {reason}
              </span>
            ))}
          </div>
        ) : null}

        <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1 text-xs leading-5 text-muted-foreground">
          <span className="num inline-flex items-center gap-1" title="来源数">
            <Layers className="size-3.5" aria-hidden="true" />
            来源 {fmtNumber(sources)}
          </span>
          <span className="num inline-flex items-center gap-1" title="独立出处">
            <Radio className="size-3.5" aria-hidden="true" />
            独立出处 {fmtNumber(origins)}
          </span>
          <span className="num" title={fmtDateTime(timestamp)}>
            {fmtRelative(timestamp)}
          </span>
          {scopeId && typeof event.scopeId === "string" ? null : null}
        </div>
        {footer ? <div className="relative z-10 pt-1">{footer}</div> : null}
      </CardContent>
    </Card>
  );
}

export function EventStatusInline({ value }: { value: unknown }) {
  return <StatusBadge kind="verification" value={value} />;
}
