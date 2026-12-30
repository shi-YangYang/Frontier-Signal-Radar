"use client";

import { History } from "lucide-react";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/beui";
import { VerificationBadge } from "@/components/ui/feedback";
import { fmtDateTime } from "@/lib/format";
import { optionalNumber, optionalText, toText, type AnyRecord } from "@/lib/normalize";

export function RevisionsCard({
  revisions,
  currentRev,
}: {
  revisions: AnyRecord[];
  currentRev?: number;
}) {
  const sorted = [...revisions].sort(
    (a, b) => (optionalNumber(b.rev ?? b.version) ?? 0) - (optionalNumber(a.rev ?? a.version) ?? 0),
  );

  return (
    <Card size="compact" className="gap-4">
      <CardHeader className="flex-row items-center gap-2 px-4 sm:px-5">
        <span className="grid size-8 place-items-center rounded-full bg-muted text-muted-foreground">
          <History className="size-4" aria-hidden="true" />
        </span>
        <div>
          <CardTitle as="h2" className="text-base font-semibold">
            修订历史
          </CardTitle>
          <p className="text-xs text-muted-foreground">
            {currentRev ? `当前版本 v${currentRev}` : "保留每次实质变更"}
          </p>
        </div>
      </CardHeader>
      <CardContent className="px-4 sm:px-5">
        {sorted.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border bg-background/60 px-4 py-5 text-sm leading-6 text-muted-foreground">
            暂无修订记录。
          </p>
        ) : (
          <ol className="relative space-y-2 before:absolute before:bottom-2 before:left-[7px] before:top-2 before:w-px before:bg-border">
            {sorted.map((revision, index) => {
              const rev = optionalNumber(revision.rev ?? revision.version);
              const headline = toText(revision.headline ?? revision.title ?? revision.summary, "未命名修订");
              const summary = toText(revision.summary ?? revision.description);
              const reason = toText(
                revision.changeReason ?? revision.change_reason ?? revision.reason,
              );
              const createdAt = revision.createdAt ?? revision.created_at ?? revision.updatedAt;
              return (
                <li key={toText(revision.id, `${rev ?? index}`)} className="relative pl-6">
                  <span
                    aria-hidden="true"
                    className="absolute left-[3px] top-3.5 size-[9px] rounded-full border-2 border-card bg-[var(--primary)]"
                  />
                  <details
                    open={index === 0 ? true : undefined}
                    className="rounded-xl border border-border/80 bg-background/55 px-3.5 py-2.5"
                  >
                    <summary className="cursor-pointer list-none">
                      <span className="flex flex-wrap items-center gap-2">
                        {rev !== null ? (
                          <span className="num chip border-primary/25 text-[var(--primary)]">v{rev}</span>
                        ) : null}
                        <span className="min-w-0 flex-1 text-sm font-medium leading-6 text-foreground">
                          {headline}
                        </span>
                        <VerificationBadge value={revision.verification} />
                      </span>
                      <span className="mt-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                        <time>{fmtDateTime(createdAt)}</time>
                        {reason ? <span>· {reason}</span> : null}
                      </span>
                    </summary>
                    <div className="mt-2.5 border-t border-border/70 pt-2.5 text-sm leading-6 text-foreground/80">
                      {summary ? <p className="prose-fragment">{summary}</p> : <p className="text-muted-foreground">本版本未记录摘要。</p>}
                      {optionalText(revision.createdBy ?? revision.created_by) ? (
                        <p className="mt-1.5 text-xs text-muted-foreground">
                          操作者：{toText(revision.createdBy ?? revision.created_by)}
                        </p>
                      ) : null}
                    </div>
                  </details>
                </li>
              );
            })}
          </ol>
        )}
      </CardContent>
    </Card>
  );
}
