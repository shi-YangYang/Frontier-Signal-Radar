"use client";

import { FileText, ListChecks } from "lucide-react";
import {
  Card,
  CardAction,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { VerificationBadge } from "@/components/ui/feedback";
import { rightsLabel } from "@/lib/labels";
import { optionalText, toRecord, toText, type AnyRecord } from "@/lib/normalize";
import { citationsForFact, type FactRecord } from "../detail-utils";

export function FactsCard({
  facts,
  evidence,
  onOpenEvidence,
}: {
  facts: FactRecord[];
  evidence: AnyRecord[];
  onOpenEvidence: (evidenceId: string) => void;
}) {
  return (
    <Card size="compact" className="gap-4">
      <CardHeader className="flex-row items-center justify-between gap-3 px-4 sm:px-5">
        <div className="flex items-center gap-2">
          <span className="grid size-8 place-items-center rounded-full bg-primary/10 text-[var(--primary)]">
            <ListChecks className="size-4" aria-hidden="true" />
          </span>
          <div>
            <CardTitle as="h2" className="text-base font-semibold">
              事实与证据
            </CardTitle>
            <p className="text-xs text-muted-foreground">
              {facts.length} 条事实 · {evidence.length} 条证据
            </p>
          </div>
        </div>
        <CardAction className="static justify-self-auto">
          {evidence.length > 0 ? (
            <Button
              variant="secondary"
              size="sm"
              onClick={() => onOpenEvidence(toText(evidence[0]?.id, "ev-0"))}
            >
              <FileText className="size-3.5" aria-hidden="true" />
              查看证据
            </Button>
          ) : null}
        </CardAction>
      </CardHeader>

      <CardContent className="space-y-4 px-4 sm:px-5">
        {facts.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border bg-background/60 px-4 py-5 text-sm leading-6 text-muted-foreground">
            暂无可展示的事实条目。可以查看下方全部来源，或等待内容复核完成。
          </p>
        ) : (
          <ol className="space-y-2.5">
            {facts.map((fact, index) => {
              const citations = citationsForFact(fact, evidence);
              return (
                <li
                  key={fact.id ?? `${index}-${fact.statement.slice(0, 24)}`}
                  className="rounded-xl border border-border/80 bg-background/55 px-3.5 py-3.5"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="num grid size-5 place-items-center rounded-full bg-muted text-[11px] font-semibold text-muted-foreground">
                      {index + 1}
                    </span>
                    {fact.kind ? (
                      <span className="chip">
                        {fact.kind === "assumption" ? "假设" : fact.kind === "fact" ? "事实" : fact.kind}
                      </span>
                    ) : null}
                    {fact.verification ? <VerificationBadge value={fact.verification} /> : null}
                  </div>
                  <p className="mt-2 text-[15px] leading-7 text-foreground">{fact.statement}</p>
                  {citations.length > 0 ? (
                    <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                      <span className="text-[11px] text-muted-foreground">引证</span>
                      {citations.map((citation) => (
                        <button
                          key={`${citation.id}-${citation.index}`}
                          type="button"
                          onClick={() => onOpenEvidence(citation.id)}
                          aria-label={`查看证据 ${citation.index + 1}`}
                          title="打开证据详情"
                          className="num inline-flex h-6 items-center rounded-md border border-primary/25 bg-primary/5 px-1.5 text-xs font-semibold text-[var(--primary)] transition-colors hover:bg-primary/10 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                        >
                          [{citation.index + 1}]
                        </button>
                      ))}
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ol>
        )}

        {evidence.length > 0 ? (
          <details className="rounded-xl border border-border bg-background/40 px-3.5 py-2.5">
            <summary className="cursor-pointer list-none text-sm font-medium text-muted-foreground hover:text-foreground">
              查看全部来源（{evidence.length}）
            </summary>
            <ul className="mt-2.5 space-y-1.5">
              {evidence.map((item, index) => {
                const record = toRecord(item);
                const id = toText(record.id, `ev-${index}`);
                const source = toRecord(record.source);
                const title = toText(
                  record.title ?? record.postTitle ?? record.evidenceTitle,
                  "未命名来源",
                );
                const publisher = toText(
                  record.publisher ??
                    record.sourceName ??
                    source.name ??
                    record.sourceId,
                  "发布者未知",
                );
                const rights = toText(record.rights ?? record.contentLevel ?? record.content_level);
                return (
                  <li key={`${id}-${index}`} className="flex items-center justify-between gap-3 rounded-lg px-1.5 py-1.5 hover:bg-muted/50">
                    <div className="flex min-w-0 items-start gap-2">
                      <span className="num mt-0.5 w-5 shrink-0 text-[11px] text-muted-foreground">
                        [{index + 1}]
                      </span>
                      <div className="min-w-0">
                        <p className="truncate text-sm text-foreground">{title}</p>
                        <p className="truncate text-xs text-muted-foreground">
                          {publisher}
                          {rights ? ` · ${rightsLabel(rights)}` : ""}
                        </p>
                      </div>
                    </div>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="shrink-0"
                      onClick={() => onOpenEvidence(id)}
                    >
                      查看
                    </Button>
                  </li>
                );
              })}
            </ul>
          </details>
        ) : null}
      </CardContent>
    </Card>
  );
}

export function factKey(fact: FactRecord, index: number): string {
  return optionalText(fact.id) ?? `${index}-${fact.statement}`;
}
