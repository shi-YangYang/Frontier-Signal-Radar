"use client";

import { useEffect, useMemo, useState } from "react";
import { Building2, LoaderCircle, Sparkles } from "lucide-react";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  toast,
} from "@/components/ui/beui";
import { Button } from "@/components/ui/button";
import { InlineAlert, StatusBadge } from "@/components/ui/feedback";
import { FieldSelect } from "@/components/ui/form";
import { post, toApiError, withQuery, type ApiError } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import {
  listOf,
  optionalText,
  textList,
  toBool,
  toRecord,
  toText,
  type AnyRecord,
} from "@/lib/normalize";

const GENERATED_BY_LABELS: Record<string, string> = {
  rules: "规则",
  rule: "规则",
  offline_rules: "离线规则",
  offline: "离线规则",
  model: "模型",
  ai: "模型",
  llm: "模型",
  hybrid: "模型 + 规则",
};

function generatedByLabel(value: string): string {
  return GENERATED_BY_LABELS[value.toLowerCase()] ?? value;
}

export function ImpactsCard({
  eventId,
  scopeId,
  impacts,
  reason,
  onGenerated,
}: {
  eventId: string;
  scopeId?: string;
  impacts: AnyRecord[];
  reason?: string;
  onGenerated?: () => void | Promise<void>;
}) {
  const [selectedProfileId, setSelectedProfileId] = useState("");
  const [generating, setGenerating] = useState(false);
  const [generateError, setGenerateError] = useState<ApiError | null>(null);
  const [notice, setNotice] = useState<{
    reused: boolean;
    degraded: boolean;
    degradedReason?: string;
  } | null>(null);

  const profilesQuery = useApi<unknown>(
    eventId ? withQuery("/profiles", { scopeId: scopeId || undefined, status: "active" }) : null,
  );
  const profiles = useMemo(() => listOf(profilesQuery.data), [profilesQuery.data]);

  useEffect(() => {
    if (profiles.length === 0) {
      setSelectedProfileId("");
      return;
    }
    setSelectedProfileId((current) =>
      profiles.some((profile) => toText(profile.id) === current)
        ? current
        : toText(profiles[0].id),
    );
  }, [profiles]);

  useEffect(() => {
    setGenerateError(null);
    setNotice(null);
  }, [eventId]);

  const generate = async () => {
    if (!selectedProfileId || generating) return;
    setGenerating(true);
    setGenerateError(null);
    setNotice(null);
    try {
      const response = await post<unknown>(
        `/events/${encodeURIComponent(eventId)}/impacts/generate`,
        { profileId: selectedProfileId },
      );
      const root = toRecord(response.data);
      const impact = toRecord(root.impact ?? root);
      const degradedReason = optionalText(
        root.degradedReason ??
          root.degraded_reason ??
          impact.degradedReason ??
          impact.degraded_reason,
      );
      const degraded =
        toBool(root.degraded) || toBool(impact.degraded) || Boolean(degradedReason);
      const reused = root.reused === true;
      setNotice({ reused, degraded, degradedReason });
      toast.success(reused ? "已复用现有影响分析" : "影响分析已生成");
      await onGenerated?.();
    } catch (err) {
      setGenerateError(toApiError(err));
    } finally {
      setGenerating(false);
    }
  };

  const generateErrorTitle =
    generateError?.status === 403 || generateError?.status === 404
      ? "内容不可用或无权访问"
      : "影响分析未生成";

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
        <div className="flex flex-col gap-2.5 rounded-xl border border-border bg-background/55 p-3 sm:flex-row sm:items-end sm:justify-between">
          <div className="min-w-0 flex-1">
            {profilesQuery.loading && !profilesQuery.data ? (
              <p className="text-xs leading-5 text-muted-foreground">正在读取可用画像…</p>
            ) : profilesQuery.error && !profilesQuery.data ? (
              <div className="flex flex-wrap items-center gap-2">
                <p role="alert" className="text-xs leading-5 text-destructive">
                  画像加载失败：{profilesQuery.error.message}
                </p>
                <Button variant="ghost" size="sm" type="button" onClick={profilesQuery.refresh}>
                  重试
                </Button>
              </div>
            ) : profiles.length === 0 ? (
              <p className="text-xs leading-5 text-muted-foreground">
                暂无已生效画像，无法生成影响分析。
              </p>
            ) : profiles.length === 1 ? (
              <p className="text-xs leading-5 text-muted-foreground">
                画像：{toText(profiles[0].name, "未命名画像")}
              </p>
            ) : (
              <FieldSelect
                label="画像"
                value={selectedProfileId}
                onValueChange={setSelectedProfileId}
                options={profiles.map((profile, index) => ({
                  value: toText(profile.id, `profile-${index}`),
                  label: toText(profile.name, "未命名画像"),
                }))}
                disabled={generating}
              />
            )}
          </div>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => void generate()}
            disabled={generating || profilesQuery.loading || !selectedProfileId}
          >
            {generating ? (
              <LoaderCircle className="size-3.5 animate-spin" aria-hidden="true" />
            ) : (
              <Sparkles className="size-3.5" aria-hidden="true" />
            )}
            {generating ? "正在生成…" : "生成影响分析"}
          </Button>
        </div>

        {generateError ? (
          <InlineAlert variant="danger" title={generateErrorTitle}>
            {generateError.status === 403 || generateError.status === 404
              ? "内容不可用或无权访问。"
              : generateError.message || "请稍后重试。"}
          </InlineAlert>
        ) : null}

        {notice ? (
          <>
            {notice.degraded ? (
              <InlineAlert variant="warning" title="影响分析为降级结果">
                {notice.degradedReason || "模型未配置或调用失败，当前使用离线规则生成。"}
              </InlineAlert>
            ) : null}
            {notice.reused ? (
              <div>
                <span className="chip">已复用现有结果</span>
              </div>
            ) : null}
          </>
        ) : null}

        {impacts.length === 0 ? (
          <p className="rounded-xl border border-dashed border-border bg-background/60 px-4 py-5 text-sm leading-6 text-muted-foreground">
            {reason || "当前范围暂无影响分析，系统不会自动外推影响。"}
          </p>
        ) : (
          impacts.map((impact, index) => {
            const id = toText(impact.id, `impact-${index}`);
            const hypothesis = toText(impact.hypothesis ?? impact.summary ?? impact.impact);
            const condition = toText(impact.condition ?? impact.conditions ?? impact.applicableWhen);
            const check = toText(impact.check ?? impact.verification ?? impact.validation ?? impact.suggestion);
            const status = toText(impact.status, "active");
            const generatedBy = optionalText(impact.generatedBy ?? impact.generated_by);
            const model = optionalText(impact.model);
            const degradedReason = optionalText(impact.degradedReason ?? impact.degraded_reason);
            const degraded = toBool(impact.degraded) || Boolean(degradedReason);
            const impactError = optionalText(impact.error ?? impact.errorMessage ?? impact.error_message);
            const evidenceIds = textList(impact.evidenceIds ?? impact.evidence_ids ?? impact.evidence);
            const profileRev = optionalText(
              impact.profileRevision ?? impact.profile_revision ?? impact.profileRev ?? impact.profile_rev,
            );
            const profileName = optionalText(impact.profileName ?? impact.profile_name);
            const active = status === "active";
            return (
              <article
                key={id}
                className="rounded-xl border border-border/80 bg-background/55 px-3.5 py-3.5"
              >
                <div className="flex flex-wrap items-center gap-1.5">
                  <StatusBadge
                    tone={active ? "info" : status === "expired" ? "warning" : "neutral"}
                    label={active ? "生效中" : status === "expired" ? "已过期" : status}
                  />
                  {profileName ? <span className="chip">{profileName}</span> : null}
                  {profileRev ? <span className="chip">画像 v{profileRev}</span> : null}
                  {generatedBy ? (
                    <span className="chip">生成方式 {generatedByLabel(generatedBy)}</span>
                  ) : null}
                  {model ? <span className="chip">模型 {model}</span> : null}
                  {degraded ? (
                    <span className="chip text-[var(--warning)]">降级结果</span>
                  ) : null}
                </div>
                <p className="mt-2.5 text-[15px] font-medium leading-6 text-foreground">
                  {hypothesis || "未提供影响说明"}
                </p>
                {degraded ? (
                  <p className="mt-2 text-xs leading-5 text-[var(--warning)]">
                    降级原因：{degradedReason || "模型未配置或调用失败，使用离线规则生成。"}
                  </p>
                ) : null}
                {impactError ? (
                  <p role="alert" className="mt-2 text-xs leading-5 text-destructive">
                    {impactError}
                  </p>
                ) : null}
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
