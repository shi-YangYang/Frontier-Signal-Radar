"use client";

import { Building2 } from "lucide-react";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/beui";
import { StatusBadge } from "@/components/ui/feedback";
import { optionalText, textList, toText, type AnyRecord } from "@/lib/normalize";

export function ImpactsCard({ impacts }: { impacts: AnyRecord[] }) {
  return (
    <Card size="compact" className="gap-4">
      <CardHeader className="px-4 sm:px-5">
        <div className="flex items-center gap-2">
          <span className="grid size-8 place-items-center rounded-full bg-primary/10 text-[var(--primary)]">
            <Building2 className="size-4" aria-hidden="true" />
          </span>
          <div>
            <CardTitle as="h2" className="text-base font-semibold">
              对本团队可能的影响
            </CardTitle>
            <p className="mt-0.5 text-xs leading-5 text-muted-foreground">
              仅展示当前范围内由已生效画像生成的条件化判断。
            </p>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-2.5 px-4 sm:px-5">
        {impacts.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border bg-background/60 px-4 py-5 text-sm leading-6 text-muted-foreground">
            当前范围暂无影响分析，系统不会自动外推影响。
          </p>
        ) : (
          impacts.map((impact, index) => {
            const id = toText(impact.id, `impact-${index}`);
            const hypothesis = toText(impact.hypothesis ?? impact.summary ?? impact.impact);
            const condition = toText(impact.condition ?? impact.conditions ?? impact.applicableWhen);
            const check = toText(impact.check ?? impact.verification ?? impact.validation ?? impact.suggestion);
            const status = toText(impact.status, "active");
            const model = optionalText(impact.model ?? impact.generatedBy ?? impact.generated_by);
            const evidenceIds = textList(impact.evidenceIds ?? impact.evidence_ids ?? impact.evidence);
            const profileRev = optionalText(
              impact.profileRevision ?? impact.profile_revision ?? impact.profileRev ?? impact.profile_rev,
            );
            const active = status === "active";
            return (
              <article
                key={id}
                className="rounded-xl border border-border/80 bg-background/55 px-3.5 py-3.5"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <StatusBadge
                    tone={active ? "info" : status === "expired" ? "warning" : "neutral"}
                    label={active ? "生效中" : status === "expired" ? "已过期" : status}
                  />
                  {profileRev ? <span className="chip">画像 v{profileRev}</span> : null}
                  {model ? <span className="chip">生成：{model}</span> : null}
                </div>
                <p className="mt-2.5 text-[15px] font-medium leading-6 text-foreground">
                  {hypothesis || "未提供影响说明"}
                </p>
                <dl className="mt-3 grid gap-2.5 text-sm sm:grid-cols-2">
                  <div className="rounded-lg bg-card/70 px-3 py-2.5">
                    <dt className="text-xs text-muted-foreground">适用条件</dt>
                    <dd className="mt-1 leading-6 text-foreground/85">{condition || "—"}</dd>
                  </div>
                  <div className="rounded-lg bg-card/70 px-3 py-2.5">
                    <dt className="text-xs text-muted-foreground">验证建议</dt>
                    <dd className="mt-1 leading-6 text-foreground/85">{check || "—"}</dd>
                  </div>
                </dl>
                {evidenceIds.length > 0 ? (
                  <p className="num mt-2.5 text-xs text-muted-foreground">
                    依据证据 {evidenceIds.length} 条
                  </p>
                ) : null}
              </article>
            );
          })
        )}
      </CardContent>
    </Card>
  );
}
