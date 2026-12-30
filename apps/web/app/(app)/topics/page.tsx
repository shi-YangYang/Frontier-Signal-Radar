"use client";

import { useMemo } from "react";
import Link from "next/link";
import { FolderKanban, Plus } from "lucide-react";
import { useSession } from "@/components/providers";
import { Card, CardContent } from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/feedback";
import { PageHeader, PageStack } from "@/components/ui/page";
import { withQuery } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import { useApi } from "@/lib/hooks";
import { listOf, toText } from "@/lib/normalize";
import { buttonClass } from "@/lib/ui";

export default function TopicsPage() {
  const { scopeId } = useSession();
  const query = useApi<unknown>(withQuery("/topics", { scopeId: scopeId || undefined, limit: 50 }));
  const topics = useMemo(() => listOf(query.data), [query.data]);

  return (
    <PageStack>
      <PageHeader
        eyebrow="研究"
        title="专题"
        description="把自动匹配与手工收录的研究问题集中管理；手工排除始终优先。"
        actions={
          <>
            <Link href="/team" className={buttonClass("secondary", "sm", "h-9")}>
              <Plus className="size-3.5" aria-hidden="true" />
              创建专题
            </Link>
            <Link href="/trends" className={buttonClass("secondary", "sm", "h-9")}>趋势雷达</Link>
          </>
        }
      />
      {query.loading && !query.data ? <LoadingState label="正在读取专题…" rows={4} /> : query.error && !query.data ? (
        <ErrorState error={query.error} onRetry={query.refresh} />
      ) : topics.length === 0 ? (
        <EmptyState icon={FolderKanban} title="当前范围还没有专题" description="在团队空间创建专题，设置研究问题、纳入与排除条件。" action={<Link href="/team" className={buttonClass("primary", "sm")}>前往团队空间</Link>} />
      ) : (
        <div className="grid gap-3 lg:grid-cols-2">
          {topics.map((topic, index) => {
            const id = toText(topic.id, `topic-${index}`);
            return (
              <Link key={id} href={`/topics/${encodeURIComponent(id)}`} className="group block">
                <Card size="compact" interactive className="h-full gap-2.5 py-4 transition-colors group-hover:border-border-strong">
                  <CardContent className="space-y-2 px-4">
                    <div className="flex items-start justify-between gap-2">
                      <h2 className="text-[15px] font-semibold leading-6 text-foreground group-hover:text-[var(--primary)]">{toText(topic.name ?? topic.title, "未命名专题")}</h2>
                      {topic.archived ? <span className="chip">已归档</span> : null}
                    </div>
                    <p className="line-clamp-2 text-sm leading-6 text-muted-foreground">{toText(topic.question ?? topic.description, "暂无研究问题")}</p>
                    {topic.pinnedConclusion || topic.pinned_conclusion ? (
                      <p className="line-clamp-2 rounded-lg border-l-2 border-primary/40 bg-primary/5 px-3 py-2 text-xs leading-5 text-foreground/80">
                        结论：{toText(topic.pinnedConclusion ?? topic.pinned_conclusion)}
                      </p>
                    ) : null}
                    <p className="text-xs text-muted-foreground">
                      {topic.reviewDate || topic.review_date ? `复查日 ${fmtDate(topic.reviewDate ?? topic.review_date)}` : "未设置复查日"}
                    </p>
                  </CardContent>
                </Card>
              </Link>
            );
          })}
        </div>
      )}
    </PageStack>
  );
}
